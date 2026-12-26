import ast
import operator
from decimal import Decimal


class FormulaEvaluationError(ValueError):
    code = "FORMULA_EVALUATION_ERROR"


_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


class SafeFormulaEvaluator:
    @classmethod
    def evaluate(cls, expression: str, variables: dict[str, Decimal]) -> Decimal:
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError as exc:
            raise FormulaEvaluationError("Invalid formula syntax") from exc
        return Decimal(str(cls._node(tree.body, variables)))

    @classmethod
    def _node(cls, node, variables):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name):
            if node.id not in variables:
                raise FormulaEvaluationError(f"Unknown variable: {node.id}")
            return Decimal(str(variables[node.id]))
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            left, right = cls._node(node.left, variables), cls._node(node.right, variables)
            if isinstance(node.op, ast.Div) and right == 0:
                raise FormulaEvaluationError("Division by zero")
            return _BINARY[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](cls._node(node.operand, variables))
        raise FormulaEvaluationError("Expression contains unsupported syntax")
