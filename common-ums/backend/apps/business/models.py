from apps.catalog.models import Unit, Utility
from apps.common.models import ActiveModel, BaseModel
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Organization, Site
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class ContractStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    EXPIRED = "EXPIRED", "Expired"
    TERMINATED = "TERMINATED", "Terminated"


class TariffRuleType(models.TextChoices):
    FIXED = "FIXED", "Fixed"
    UNIT_RATE = "UNIT_RATE", "Unit Rate"
    TIERED = "TIERED", "Tiered"
    TIME_OF_USE = "TIME_OF_USE", "Time of Use"
    DEMAND = "DEMAND", "Demand"
    TAX = "TAX", "Tax"
    SURCHARGE = "SURCHARGE", "Surcharge"
    DISCOUNT = "DISCOUNT", "Discount"


class UtilityContract(ActiveModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="utility_contracts"
    )
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="utility_contracts")
    utility = models.ForeignKey(Utility, on_delete=models.PROTECT, related_name="contracts")
    name = models.CharField(max_length=255)
    contract_number = models.CharField(max_length=100, blank=True)
    provider_name = models.CharField(max_length=255, blank=True)
    account_number = models.CharField(max_length=100, blank=True)
    status = models.CharField(
        max_length=20, choices=ContractStatus.choices, default=ContractStatus.DRAFT, db_index=True
    )
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)
    currency_code = models.CharField(max_length=3, default="BDT")
    billing_day = models.PositiveSmallIntegerField(null=True, blank=True)

    def clean(self):
        if self.site.organization_id != self.organization_id:
            raise ValidationError({"site": "Contract site must belong to organization."})
        if self.valid_to and self.valid_to < self.valid_from:
            raise ValidationError({"valid_to": "End date cannot precede start date."})
        if self.billing_day is not None and not 1 <= self.billing_day <= 31:
            raise ValidationError({"billing_day": "Billing day must be 1..31."})


class ContractMeter(BaseModel):
    contract = models.ForeignKey(UtilityContract, on_delete=models.CASCADE, related_name="meters")
    device = models.ForeignKey(Device, on_delete=models.PROTECT, related_name="utility_contracts")
    multiplier = models.DecimalField(max_digits=20, decimal_places=8, default=1)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)


class TariffPlan(ActiveModel):
    contract = models.ForeignKey(
        UtilityContract, on_delete=models.CASCADE, related_name="tariff_plans"
    )
    name = models.CharField(max_length=255)
    version = models.PositiveIntegerField()
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["contract", "version"], name="uq_tariff_version")
        ]


class TariffRule(ActiveModel):
    tariff_plan = models.ForeignKey(TariffPlan, on_delete=models.CASCADE, related_name="rules")
    name = models.CharField(max_length=255)
    rule_type = models.CharField(max_length=30, choices=TariffRuleType.choices)
    priority = models.PositiveIntegerField(default=100)
    rate = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    fixed_amount = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    minimum_quantity = models.DecimalField(max_digits=20, decimal_places=6, null=True, blank=True)
    maximum_quantity = models.DecimalField(max_digits=20, decimal_places=6, null=True, blank=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    days_of_week = models.JSONField(default=list, blank=True)
    percentage = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)

    class Meta:
        ordering = ["priority", "id"]


class EmissionFactor(ActiveModel):
    organization = models.ForeignKey(
        Organization,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="emission_factors",
    )
    utility = models.ForeignKey(Utility, on_delete=models.PROTECT, related_name="emission_factors")
    name = models.CharField(max_length=255)
    factor = models.DecimalField(max_digits=24, decimal_places=12)
    input_unit = models.ForeignKey(
        Unit, on_delete=models.PROTECT, related_name="emission_input_factors"
    )
    output_unit = models.ForeignKey(
        Unit, on_delete=models.PROTECT, related_name="emission_output_factors"
    )
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)
    source = models.CharField(max_length=255, blank=True)


class ReferenceQuantity(ActiveModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="reference_quantities"
    )
    site = models.ForeignKey(
        Site, null=True, blank=True, on_delete=models.CASCADE, related_name="reference_quantities"
    )
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="reference_quantities")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_reference_quantity")
        ]


class ReferenceQuantityValue(BaseModel):
    reference_quantity = models.ForeignKey(
        ReferenceQuantity, on_delete=models.CASCADE, related_name="values"
    )
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    value = models.DecimalField(max_digits=24, decimal_places=8)
    source = models.CharField(max_length=100, blank=True)


class DerivedMetricCalculationType(models.TextChoices):
    FORMULA = "FORMULA", "Formula"
    CONSUMPTION = "CONSUMPTION", "Consumption"
    TARIFF = "TARIFF", "Tariff"
    EMISSION = "EMISSION", "Emission"


class DerivedMetric(ActiveModel):
    organization = models.ForeignKey(
        Organization,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="derived_metrics",
    )
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    unit = models.ForeignKey(
        Unit, null=True, blank=True, on_delete=models.PROTECT, related_name="derived_metrics"
    )
    calculation_type = models.CharField(
        max_length=30,
        choices=DerivedMetricCalculationType.choices,
        default=DerivedMetricCalculationType.FORMULA,
    )
    decimal_places = models.PositiveSmallIntegerField(default=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_derived_metric_code")
        ]


class FormulaStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    RETIRED = "RETIRED", "Retired"


class DerivedMetricFormula(BaseModel):
    derived_metric = models.ForeignKey(
        DerivedMetric, on_delete=models.CASCADE, related_name="formulas"
    )
    version = models.PositiveIntegerField()
    expression = models.TextField()
    status = models.CharField(
        max_length=20, choices=FormulaStatus.choices, default=FormulaStatus.DRAFT
    )
    valid_from = models.DateTimeField()
    valid_to = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="derived_formulas",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["derived_metric", "version"], name="uq_formula_version")
        ]


class FormulaVariableSource(models.TextChoices):
    TELEMETRY_METRIC = "TELEMETRY_METRIC", "Telemetry Metric"
    DERIVED_METRIC = "DERIVED_METRIC", "Derived Metric"
    REFERENCE_QUANTITY = "REFERENCE_QUANTITY", "Reference Quantity"
    CONSTANT = "CONSTANT", "Constant"


class FormulaVariable(BaseModel):
    formula = models.ForeignKey(
        DerivedMetricFormula, on_delete=models.CASCADE, related_name="variables"
    )
    name = models.CharField(max_length=100)
    source_type = models.CharField(max_length=30, choices=FormulaVariableSource.choices)
    required = models.BooleanField(default=True)
    default_value = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["formula", "name"], name="uq_formula_variable")
        ]


class FormulaVariableBinding(ActiveModel):
    variable = models.ForeignKey(FormulaVariable, on_delete=models.CASCADE, related_name="bindings")
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="formula_bindings"
    )
    site = models.ForeignKey(
        Site, null=True, blank=True, on_delete=models.CASCADE, related_name="formula_bindings"
    )
    device = models.ForeignKey(
        Device, null=True, blank=True, on_delete=models.PROTECT, related_name="formula_bindings"
    )
    device_model_metric = models.ForeignKey(
        DeviceModelMetric,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="formula_bindings",
    )
    reference_quantity = models.ForeignKey(
        ReferenceQuantity,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="formula_bindings",
    )
    derived_metric = models.ForeignKey(
        DerivedMetric,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="formula_bindings",
    )
    constant_value = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True)
    valid_from = models.DateTimeField()
    valid_to = models.DateTimeField(null=True, blank=True)


class CalculationQuality(models.TextChoices):
    GOOD = "GOOD", "Good"
    PARTIAL = "PARTIAL", "Partial"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA", "Insufficient Data"
    INVALID_INPUT = "INVALID_INPUT", "Invalid Input"
    CALCULATION_ERROR = "CALCULATION_ERROR", "Calculation Error"


class CalculationRun(BaseModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="calculation_runs"
    )
    site = models.ForeignKey(
        Site, null=True, blank=True, on_delete=models.CASCADE, related_name="calculation_runs"
    )
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    status = models.CharField(max_length=20, default="PENDING", db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)


class DerivedMetricValue(BaseModel):
    derived_metric = models.ForeignKey(
        DerivedMetric, on_delete=models.PROTECT, related_name="values"
    )
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="derived_metric_values"
    )
    site = models.ForeignKey(
        Site, null=True, blank=True, on_delete=models.CASCADE, related_name="derived_metric_values"
    )
    formula = models.ForeignKey(
        DerivedMetricFormula,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="calculated_values",
    )
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    value = models.DecimalField(max_digits=30, decimal_places=12, null=True)
    quality = models.CharField(
        max_length=30, choices=CalculationQuality.choices, default=CalculationQuality.GOOD
    )
    data_completeness = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    input_snapshot = models.JSONField(default=dict, blank=True)


class UtilityRollupRevision(BaseModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="utility_rollup_revisions"
    )
    code = models.CharField(max_length=64)
    revision = models.PositiveIntegerField()
    definition = models.JSONField()
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "code", "revision"), name="uq_utility_rollup_revision"
            )
        ]


class EmissionInventoryRevision(BaseModel):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    code = models.CharField(max_length=64)
    version = models.PositiveIntegerField()
    definition = models.JSONField()
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "code", "version"), name="uq_emission_inventory_version"
            )
        ]


class EmissionInventoryResult(BaseModel):
    inventory = models.ForeignKey(
        EmissionInventoryRevision, on_delete=models.PROTECT, related_name="results"
    )
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    evidence = models.JSONField()
    calculation_run = models.OneToOneField(CalculationRun, on_delete=models.PROTECT)

    class Meta:
        indexes = [models.Index(fields=("inventory", "period_start", "period_end", "-id"))]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(period_end__gt=models.F("period_start")),
                name="ck_emission_result_period",
            )
        ]
