from dataclasses import dataclass
from decimal import Decimal

from apps.business.models import TariffRuleType


class ConsumptionCalculationError(ValueError):
    code = "CONSUMPTION_CALCULATION_ERROR"


class ConsumptionCalculator:
    @staticmethod
    def counter_delta(first_value, last_value, multiplier=Decimal("1")):
        delta = Decimal(str(last_value)) - Decimal(str(first_value))
        if delta < 0:
            raise ConsumptionCalculationError("Counter reset or rollover detected")
        return delta * Decimal(str(multiplier))


class EmissionCalculator:
    @staticmethod
    def calculate(consumption, factor):
        return Decimal(str(consumption)) * Decimal(str(factor))


@dataclass(frozen=True)
class TariffCalculationResult:
    energy_charge: Decimal
    fixed_charge: Decimal
    surcharge: Decimal
    discount: Decimal
    tax: Decimal
    total: Decimal


class TariffCalculator:
    @classmethod
    def calculate(cls, plan, quantity):
        quantity = Decimal(str(quantity))
        energy = fixed = surcharge = discount = tax = Decimal("0")
        for rule in plan.rules.filter(is_active=True).order_by("priority", "id"):
            if rule.rule_type == TariffRuleType.UNIT_RATE and rule.rate is not None:
                energy += quantity * rule.rate
            elif rule.rule_type == TariffRuleType.TIERED and rule.rate is not None:
                lower = rule.minimum_quantity or Decimal("0")
                upper = rule.maximum_quantity
                tier_qty = (
                    max(Decimal("0"), quantity - lower)
                    if upper is None
                    else max(Decimal("0"), min(quantity, upper) - lower)
                )
                energy += tier_qty * rule.rate
            elif rule.rule_type == TariffRuleType.FIXED and rule.fixed_amount is not None:
                fixed += rule.fixed_amount
            elif rule.rule_type == TariffRuleType.SURCHARGE and rule.percentage is not None:
                surcharge += (energy + fixed) * rule.percentage / Decimal("100")
            elif rule.rule_type == TariffRuleType.DISCOUNT and rule.percentage is not None:
                discount += (energy + fixed + surcharge) * rule.percentage / Decimal("100")
            elif rule.rule_type == TariffRuleType.TAX and rule.percentage is not None:
                tax += (energy + fixed + surcharge - discount) * rule.percentage / Decimal("100")
        total = energy + fixed + surcharge - discount + tax
        return TariffCalculationResult(energy, fixed, surcharge, discount, tax, total)
