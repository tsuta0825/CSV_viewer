"""行の色分けルール（Qt に依存しない部分）。

1 つのルールは複数の条件を持ち、すべてを満たした行（AND）にルールの色をつける。
ルールは上にあるものほど優先する。条件の列がないファイルでは、そのルールを使わない。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

from .table_data import TableData, is_blank, to_number

# (演算子, 表示名, 値の数)
OPERATORS: list[tuple[str, str, int]] = [
    ("equals", "と等しい", 1),
    ("contains", "を含む", 1),
    ("startswith", "で始まる", 1),
    ("empty", "が空欄", 0),
    ("not_empty", "が空欄でない", 0),
    ("gt", "より大きい（数値）", 1),
    ("ge", "以上（数値）", 1),
    ("lt", "より小さい（数値）", 1),
    ("le", "以下（数値）", 1),
    ("num_eq", "と等しい（数値）", 1),
    ("between", "以上〜以下（数値）", 2),
]
OPERATOR_LABELS = {op: label for op, label, _ in OPERATORS}
OPERATOR_VALUE_COUNT = {op: count for op, _, count in OPERATORS}


@dataclass
class Condition:
    column: str
    op: str = "equals"
    value: str = ""
    value2: str = ""

    def describe(self) -> str:
        label = OPERATOR_LABELS.get(self.op, self.op)
        count = OPERATOR_VALUE_COUNT.get(self.op, 1)
        if count == 0:
            return f"{self.column} {label}"
        if count == 2:
            return f"{self.column} が {self.value}〜{self.value2}"
        return f"{self.column} が {self.value} {label}"


@dataclass
class ColorRule:
    name: str
    color: str  # "#rrggbb"
    conditions: list[Condition] = field(default_factory=list)
    enabled: bool = True

    def describe(self) -> str:
        return " かつ ".join(c.describe() for c in self.conditions) or "（条件なし）"


Predicate = Callable[[list[str]], bool]


def _make_predicate(index: int, condition: Condition) -> Predicate | None:
    """条件 1 つを、行を受け取って真偽を返す関数にする。作れないときは None。"""
    op = condition.op
    if op == "empty":
        return lambda row: is_blank(row[index])
    if op == "not_empty":
        return lambda row: not is_blank(row[index])

    text = condition.value.strip().casefold()
    if op == "equals":
        return lambda row: row[index].strip().casefold() == text
    if op == "contains":
        return lambda row: text in row[index].casefold()
    if op == "startswith":
        return lambda row: row[index].strip().casefold().startswith(text)

    low = to_number(condition.value)
    if op == "between":
        high = to_number(condition.value2)
        if low is None or high is None:
            return None
        return lambda row: (n := to_number(row[index])) is not None and low <= n <= high
    if low is None:
        return None
    compare: dict[str, Callable[[float], bool]] = {
        "gt": lambda n: n > low,
        "ge": lambda n: n >= low,
        "lt": lambda n: n < low,
        "le": lambda n: n <= low,
        "num_eq": lambda n: n == low,
    }
    check = compare.get(op)
    if check is None:
        return None
    return lambda row: (n := to_number(row[index])) is not None and check(n)


def compile_rules(rules: list[ColorRule], columns: list[str]) -> list[tuple[str, list[Predicate]]]:
    """このファイルで使えるルールだけを (色, 条件の関数) にする。

    使わないルール: オフのもの、条件がないもの、条件の列がこのファイルにないもの、
    数値の条件で値が数値として読めないもの。
    """
    compiled = []
    for rule in rules:
        if not rule.enabled or not rule.conditions:
            continue
        predicates = []
        for condition in rule.conditions:
            try:
                index = columns.index(condition.column)
            except ValueError:
                predicates = None
                break
            predicate = _make_predicate(index, condition)
            if predicate is None:
                predicates = None
                break
            predicates.append(predicate)
        if predicates:
            compiled.append((rule.color, predicates))
    return compiled


def evaluate_rules(table: TableData, rules: list[ColorRule]) -> list[str | None]:
    """元の行番号ごとに、当てはまった一番上のルールの色（なければ None）を返す。"""
    compiled = compile_rules(rules, table.columns)
    if not compiled:
        return [None] * table.row_count
    colors: list[str | None] = []
    for row in table.rows:
        color = None
        for rule_color, predicates in compiled:
            if all(predicate(row) for predicate in predicates):
                color = rule_color
                break
        colors.append(color)
    return colors


def text_color_for(background: str) -> str:
    """背景色の上で読みやすい文字色（黒か白）。"""
    value = background.lstrip("#")
    try:
        r, g, b = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return "#000000"
    return "#000000" if 0.299 * r + 0.587 * g + 0.114 * b > 150 else "#ffffff"


def rules_to_json(rules: list[ColorRule]) -> str:
    return json.dumps(
        [
            {
                "name": r.name,
                "color": r.color,
                "enabled": r.enabled,
                "conditions": [
                    {"column": c.column, "op": c.op, "value": c.value, "value2": c.value2}
                    for c in r.conditions
                ],
            }
            for r in rules
        ],
        ensure_ascii=False,
    )


def rules_from_json(text: str) -> list[ColorRule]:
    """壊れた値や形の違う値は読み飛ばす。"""
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(value, list):
        return []
    rules = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        conditions = []
        for c in entry.get("conditions", []) if isinstance(entry.get("conditions"), list) else []:
            if isinstance(c, dict) and str(c.get("op", "")) in OPERATOR_LABELS:
                conditions.append(
                    Condition(
                        str(c.get("column", "")),
                        str(c["op"]),
                        str(c.get("value", "")),
                        str(c.get("value2", "")),
                    )
                )
        rules.append(
            ColorRule(
                str(entry.get("name", "")) or "ルール",
                str(entry.get("color", "#ffd54f")),
                conditions,
                bool(entry.get("enabled", True)),
            )
        )
    return rules
