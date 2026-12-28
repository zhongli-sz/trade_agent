"""Optional numeric facts in a text prompt. No Python evaluation or business-specific fields."""

import operator
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

NAME = r"[^\s:=<>×+*/，、：]+"
OPERAND = r"[\w.]+"
NUMBER = re.compile(r"-?\d{1,12}(?:\.\d{1,6})?")
LOOKUP = re.compile(rf"({NAME})[（(]([^()（）]+)[）)]\s*=\s*(.+)")
TOTAL = re.compile(rf"({NAME})\s*=\s*求和[（(]({NAME})[）)]")
REFERENCE = re.compile(r"{{([^{}]+)}}")
MATH = re.compile(rf"({NAME})\s*=\s*({OPERAND})\s*([×*+\-])\s*({OPERAND})")
WHEN = re.compile(rf"({OPERAND})\s*(>=|<=|>|<|==)\s*({OPERAND})\s*(?:→|则)\s*({NAME})\s*=\s*(.+)")
OPS = {
    "+": operator.add,
    "-": operator.sub,
    "×": operator.mul,
    "*": operator.mul,
    ">": operator.gt,
    "<": operator.lt,
    "==": operator.eq,
    ">=": operator.ge,
    "<=": operator.le,
}


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[str, ...]
    rows: dict[tuple[str, ...], str]


@dataclass(frozen=True)
class Total:
    name: str
    source: str


@dataclass(frozen=True)
class Calculation:
    name: str
    left: str
    op: str
    right: str


@dataclass(frozen=True)
class Constraint:
    left: str
    op: str
    right: str
    output: str
    value: str


def parts(text: str):
    return tuple(s.strip() for s in re.split("[、,，]", text))


def compile_prompt(text: str, inputs: set[str], outputs: dict[str, tuple[str, ...]]):
    """Only marked lines are deterministic. All other prose goes to the model verbatim."""
    names = set(inputs)
    rules = []
    for number, line in enumerate(text.splitlines(), 1):
        prefix, sep, value = line.strip().replace("：", ":", 1).partition(":")
        if not sep or prefix not in {"取值", "计算", "约束"}:
            continue
        value = value.strip().rstrip("。")
        error = f"Prompt 第 {number} 行的{prefix}格式或字段无效"
        if prefix == "取值":
            match = LOOKUP.fullmatch(value)
            if not match:
                raise ValueError(error)
            name, columns, rows = match.groups()
            columns = parts(columns)
            if not set(columns) <= inputs:
                raise ValueError(error)
            mapping = {}
            for row in re.split("[；;]", rows):
                key, sep, amount = row.strip().partition("=")
                key = parts(key)
                if (
                    not sep
                    or not all(key)
                    or key in mapping
                    or len(key) != len(columns)
                    or not NUMBER.fullmatch(amount.strip())
                ):
                    raise ValueError(error)
                mapping[key] = amount.strip()
            rules.append(Table(name, columns, mapping))
        elif prefix == "计算" and (match := TOTAL.fullmatch(value)):
            name, source = match.groups()
            if source not in inputs:
                raise ValueError(error)
            rules.append(Total(name, source))
        else:
            match = (MATH if prefix == "计算" else WHEN).fullmatch(value)
            if not match:
                raise ValueError(error)
            if prefix == "计算":
                name, left, op, right = match.groups()
                rules.append(Calculation(name, left, op, right))
            else:
                left, op, right, output, target = match.groups()
                if output not in outputs or (outputs[output] and target not in outputs[output]):
                    raise ValueError(error)
                if any(k not in names - inputs for k in REFERENCE.findall(target)) or any(
                    c in REFERENCE.sub("", target) for c in "{}"
                ):
                    raise ValueError(error)
                rules.append(Constraint(left, op, right, output, target))
            if any(x not in names and not NUMBER.fullmatch(x) for x in (left, right)):
                raise ValueError(error)
            if prefix == "约束":
                continue
        if name in names or NUMBER.fullmatch(name):
            raise ValueError(error)
        names.add(name)
    return rules, names


def evaluate(rules, inputs: dict[str, str]):
    facts = {}
    fixed = {}

    def decimal(key):
        value = facts.get(key, inputs.get(key, key)).strip()
        if not NUMBER.fullmatch(value):
            raise ValueError(f"请核对数字字段「{key}」")
        return Decimal(value)

    def total(source):
        items = re.split(r"[,，、;；\n]", inputs[source])
        if not all(NUMBER.fullmatch(x.strip()) for x in items):
            raise ValueError(f"请核对数字明细「{source}」")
        return sum(Decimal(x.strip()) for x in items)

    for rule in rules:
        if isinstance(rule, Table):
            key = tuple(inputs[field].strip() for field in rule.columns)
            if key not in rule.rows:
                raise ValueError(f"「{rule.name}」中没有匹配项，请检查输入或补充 Prompt")
            facts[rule.name] = rule.rows[key]
            continue
        try:
            result = (
                total(rule.source)
                if isinstance(rule, Total)
                else OPS[rule.op](decimal(rule.left), decimal(rule.right))
            )
        except InvalidOperation:
            raise ValueError("计算超出数字范围") from None
        if isinstance(rule, (Calculation, Total)):
            value = format(result, "f")
            if not NUMBER.fullmatch(value):
                raise ValueError("计算超出数字范围")
            facts[rule.name] = value
        elif result:
            target = REFERENCE.sub(lambda m: facts[m[1]], rule.value)
            if fixed.setdefault(rule.output, target) != target:
                raise ValueError("命中互斥的输出约束，请核对 Prompt")
    return facts, fixed
