"""Exact calculation tools for the Requirements Analyst: date_calc and decimal_calc (blueprint section 07).

The analyst must never compute dates or money amounts itself; these tools give it exact values for the worked
examples. Both are pure functions (no workspace, no network). The agents' prompts list tool names, not argument
schemas, so the arguments are forgiving (common aliases are accepted) and every error says what to send.
"""
from __future__ import annotations

import ast
import operator
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, ROUND_UP
from decimal import Decimal, InvalidOperation, localcontext

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from finagent.tools.registry import Tool

MAX_EXPRESSION_CHARS = 2_000
ROUNDING = {
    "half_up": ROUND_HALF_UP, "half_even": ROUND_HALF_EVEN, "bankers": ROUND_HALF_EVEN, "half_down": ROUND_HALF_DOWN,
    "down": ROUND_DOWN, "truncate": ROUND_DOWN, "up": ROUND_UP, "floor": ROUND_FLOOR, "ceiling": ROUND_CEILING,
}
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
DECIMAL_USAGE = ("send {\"expression\": \"12.50 + 7.30 * 2\"} (numbers, + - * /, parentheses), or "
                 "{\"operation\": \"sum\"|\"subtract\"|\"multiply\"|\"divide\", \"values\": [\"12.50\", \"7.30\"]}, or "
                 "several at once: {\"expressions\": [\"10 * 150.00\", \"1599.99 * 0.9425\"]}; "
                 "optional \"places\" (default 2) and \"rounding\" (half_up default, half_even, down, up)")
DATE_USAGE = ("send {\"start\": \"2026-01-15\", \"days\": 30} to add days, or {\"start\": \"2026-01-15\", "
              "\"end\": \"2026-03-01\"} for the days between (end minus start), or several at once: "
              "{\"items\": [{\"start\": ..., \"days\": ...}, {\"start\": ..., \"end\": ...}]}; dates as YYYY-MM-DD")
MAX_BATCH = 20


class DecimalCalcArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    expression: str | None = Field(default=None, validation_alias=AliasChoices("expression", "expr", "formula"))
    expressions: list[str] | None = Field(default=None, max_length=MAX_BATCH,
                                          validation_alias=AliasChoices("expressions", "formulas", "batch"))
    operation: str | None = Field(default=None, validation_alias=AliasChoices("operation", "op"))
    values: list[str | int | float] | None = Field(
        default=None, validation_alias=AliasChoices("values", "operands", "amounts", "numbers"))
    places: int = Field(default=2, ge=0, le=12, validation_alias=AliasChoices("places", "decimals", "scale"))
    rounding: str = "half_up"


class DateCalcArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start: str | None = Field(default=None,
                              validation_alias=AliasChoices("start", "date", "start_date", "from_date", "issue_date"))
    days: int | None = Field(default=None, validation_alias=AliasChoices("days", "add_days", "term_days"))
    end: str | None = Field(default=None, validation_alias=AliasChoices("end", "end_date", "as_of_date", "to_date"))
    items: list[dict] | None = Field(default=None, max_length=MAX_BATCH,
                                     validation_alias=AliasChoices("items", "dates", "batch"))


def _decimal(value: object) -> Decimal:
    if isinstance(value, float):
        value = repr(value)                   # the number as written, not its binary approximation
    try:
        return Decimal(str(value).strip().replace("'", "").replace("_", ""))
    except InvalidOperation:
        raise ValueError(f"{value!r} is not a number") from None


def _evaluate(node: ast.AST) -> Decimal:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return _decimal(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _evaluate(node.operand)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        right = _evaluate(node.right)
        if isinstance(node.op, ast.Div) and right == 0:
            raise ValueError("division by zero")
        return OPERATORS[type(node.op)](_evaluate(node.left), right)
    raise ValueError("only numbers, + - * / and parentheses are allowed")


def decimal_calc(args: DecimalCalcArgs) -> dict:
    """Exact Decimal arithmetic, then one rounding to `places` with the stated rule. A batch ("expressions") is
    computed in one call, so checking every worked example does not cost one agent step each."""
    if args.expressions:
        return {"results": [_one_result(lambda e=expression: decimal_calc(
            args.model_copy(update={"expressions": None, "expression": e}))) for expression in args.expressions]}
    rule = args.rounding.strip().lower().removeprefix("round_")
    if rule not in ROUNDING:
        raise ValueError(f"unknown rounding {args.rounding!r}; use one of {', '.join(ROUNDING)}")
    with localcontext() as context:
        context.prec = 50
        if args.expression:
            text = args.expression.replace("CHF", "").replace("'", "").replace(",", "")
            if len(text) > MAX_EXPRESSION_CHARS:
                raise ValueError(f"expression longer than {MAX_EXPRESSION_CHARS} characters")
            try:
                tree = ast.parse(text.strip(), mode="eval")
            except SyntaxError:
                raise ValueError(f"cannot read the expression; {DECIMAL_USAGE}") from None
            exact, shown = _evaluate(tree), args.expression.strip()
        elif args.operation and args.values:
            values = [_decimal(v) for v in args.values]
            operation = args.operation.strip().lower()
            if operation in ("sum", "add", "total"):
                exact = sum(values, Decimal(0))
            elif operation in ("subtract", "sub", "minus", "difference"):
                exact = values[0] - sum(values[1:], Decimal(0))
            elif operation in ("multiply", "mul", "product"):
                exact = Decimal(1)
                for value in values:
                    exact *= value
            elif operation in ("divide", "div"):
                if any(v == 0 for v in values[1:]):
                    raise ValueError("division by zero")
                exact = values[0]
                for value in values[1:]:
                    exact /= value
            else:
                raise ValueError(f"unknown operation {args.operation!r}; {DECIMAL_USAGE}")
            shown = f"{operation}({', '.join(str(v) for v in values)})"
        else:
            raise ValueError(f"nothing to compute; {DECIMAL_USAGE}")
        result = exact.quantize(Decimal(1).scaleb(-args.places), rounding=ROUNDING[rule])
    return {"expression": shown, "result": str(result), "exact": format(exact.normalize(), "f"),
            "places": args.places, "rounding": rule}


def _date(text: str, name: str) -> date:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise ValueError(f"{name} {text!r} is not a date; {DATE_USAGE}") from None


def _one_result(compute) -> dict:
    """One batch entry: its result, or its error (one bad entry does not hide the others)."""
    try:
        return compute()
    except ValueError as exc:
        return {"error": str(exc)}


def date_calc(args: DateCalcArgs) -> dict:
    """Add days to a date, or count the days between two dates (end minus start); "items" computes several."""
    if args.items:
        return {"results": [_one_result(lambda item=item: date_calc(DateCalcArgs.model_validate(item)))
                            for item in args.items]}
    if args.start is None:
        raise ValueError(f"give start; {DATE_USAGE}")
    start = _date(args.start, "start")
    if args.days is not None:
        result = start + timedelta(days=args.days)
        return {"start": start.isoformat(), "days": args.days, "result": result.isoformat(),
                "weekday": result.strftime("%A")}
    if args.end is not None:
        end = _date(args.end, "end")
        return {"start": start.isoformat(), "end": end.isoformat(), "days_between": (end - start).days,
                "end_weekday": end.strftime("%A")}
    raise ValueError(f"give days or end; {DATE_USAGE}")


def decimal_calc_tool() -> Tool:
    return Tool(name="decimal_calc", args_model=DecimalCalcArgs, function=decimal_calc,
                description=f"exact money arithmetic with a stated rounding rule: {DECIMAL_USAGE}")


def date_calc_tool() -> Tool:
    return Tool(name="date_calc", args_model=DateCalcArgs, function=date_calc,
                description=f"exact date arithmetic: {DATE_USAGE}")
