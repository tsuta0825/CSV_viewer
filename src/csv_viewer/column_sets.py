"""列セット：優先列の並びに名前を付けて保存したもの（Qt に依存しない部分）。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

MAX_SHORTCUT_SETS = 9  # Ctrl+1〜Ctrl+9


@dataclass
class ColumnSet:
    name: str
    columns: list[str] = field(default_factory=list)


def sets_to_json(sets: list[ColumnSet]) -> str:
    return json.dumps(
        [{"name": s.name, "columns": list(s.columns)} for s in sets], ensure_ascii=False
    )


def sets_from_json(text: str) -> list[ColumnSet]:
    """壊れた値や形の違う値は読み飛ばす。"""
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(value, list):
        return []
    sets = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name", "")).strip()
        columns = entry.get("columns", [])
        if name and isinstance(columns, list):
            sets.append(ColumnSet(name, [str(c) for c in columns]))
    return sets


def find_by_name(sets: list[ColumnSet], name: str) -> int | None:
    return next((i for i, s in enumerate(sets) if s.name == name), None)


def matching_set(sets: list[ColumnSet], priority: list[str]) -> int | None:
    """今の優先列と同じ並びのセットがあれば、その番号（0 始まり）を返す。"""
    return next((i for i, s in enumerate(sets) if s.columns == priority), None)
