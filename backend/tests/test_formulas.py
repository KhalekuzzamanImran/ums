from decimal import Decimal

from apps.business.services.formulas import FormulaEvaluationError, SafeFormulaEvaluator
from django.test import SimpleTestCase


class FormulaEvaluationTests(SimpleTestCase):
    def test_safe_formula_arithmetic(self):
        result = SafeFormulaEvaluator.evaluate(
            "(A - B) * C",
            {"A": Decimal("100"), "B": Decimal("80"), "C": Decimal("2")},
        )
        self.assertEqual(result, Decimal("40"))

    def test_formula_rejects_code_execution(self):
        with self.assertRaises(FormulaEvaluationError):
            SafeFormulaEvaluator.evaluate('__import__("os").system("whoami")', {})
