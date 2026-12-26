import ast
import re
from collections import Counter
from decimal import Decimal

from apps.business.services.formulas import FormulaEvaluationError

UNIT = re.compile(
    r"[A-Za-z][A-Za-z0-9_]*(?:\*[A-Za-z][A-Za-z0-9_]*)*(?:/[A-Za-z][A-Za-z0-9_]*(?:\*[A-Za-z][A-Za-z0-9_]*)*)?"
)
MAX_EXPRESSION_LENGTH = 512
MAX_NODES = 64


def unit_terms(code):
    if code in {"ratio", "pct"}:
        return Counter()
    if not UNIT.fullmatch(code):
        raise FormulaEvaluationError(
            "Use an explicit product or quotient of engineering unit codes."
        )
    numerator, _, denominator = code.partition("/")
    terms = Counter(numerator.split("*"))
    if denominator:
        terms.subtract(denominator.split("*"))
    return terms


def validate_formula_units(expression, variables, target):
    if not isinstance(expression, str) or not 1 <= len(expression) <= MAX_EXPRESSION_LENGTH:
        raise FormulaEvaluationError("Formula exceeds the configured expression length.")
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, RecursionError) as exc:
        raise FormulaEvaluationError("Invalid formula syntax.") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise FormulaEvaluationError("Formula exceeds the expression complexity limit.")
    seen = set()

    def units(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = Decimal(str(node.value))
            if value.is_finite() and abs(value.adjusted()) <= 18:
                return Counter()
        if isinstance(node, ast.Name) and node.id in variables:
            seen.add(node.id)
            return unit_terms(variables[node.id])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return units(node.operand)
        if isinstance(node, ast.BinOp):
            left, right = units(node.left), units(node.right)
            if isinstance(node.op, (ast.Add, ast.Sub)):
                if left != right:
                    raise FormulaEvaluationError(
                        "Addition and subtraction require identical units."
                    )
                return left
            if isinstance(node.op, ast.Mult):
                left.update(right)
                return left
            if isinstance(node.op, ast.Div):
                left.subtract(right)
                return left
        raise FormulaEvaluationError("Formula contains unsupported operations or variables.")

    if units(tree.body) != unit_terms(target):
        raise FormulaEvaluationError("The expression and output engineering units differ.")
    if seen != variables.keys():
        raise FormulaEvaluationError("Bind only variables used by the expression.")
