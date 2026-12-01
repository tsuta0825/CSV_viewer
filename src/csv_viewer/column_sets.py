"""列セット：優先列の並びに名前を付けて保存したもの（Qt に依存しない部分）。

名前と列名の一覧の組は、変化フィルタの除外リストにも使う（ファイルの format だけ違う）。
"""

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


EXPORT_FORMAT = "csv_viewer.column_sets"
EXPORT_VERSION = 1


def export_text(sets: list[ColumnSet], export_format: str = EXPORT_FORMAT) -> str:
    """ファイルに書き出す JSON（人が読み書きしやすいよう改行・字下げ付き）。"""
    payload = {
        "format": export_format,
        "version": EXPORT_VERSION,
        "sets": [{"name": s.name, "columns": list(s.columns)} for s in sets],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def parse_import_text(
    text: str, export_format: str = EXPORT_FORMAT, label: str = "列セット"
) -> list[ColumnSet]:
    """エクスポートしたファイル、またはセットの配列だけの JSON を読む。

    読めないときは ValueError。同じ名前が何度も出てきたら最初のものを使う。
    label はエラーの文に入れる呼び名。
    """
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"JSON として読めません（{error.lineno} 行目）") from error
    if isinstance(value, dict):
        if value.get("format") not in (None, export_format):
            raise ValueError(f"{label}のファイルではありません")
        value = value.get("sets")
    if not isinstance(value, list):
        raise ValueError(f"{label}の一覧が見つかりません")
    sets: list[ColumnSet] = []
    for column_set in sets_from_json(json.dumps(value)):
        if find_by_name(sets, column_set.name) is None:
            sets.append(column_set)
    if not sets:
        raise ValueError(f"読み込める{label}がありません")
    return sets


def conflicting_names(existing: list[ColumnSet], incoming: list[ColumnSet]) -> list[str]:
    return [s.name for s in incoming if find_by_name(existing, s.name) is not None]


def unique_name(sets: list[ColumnSet], name: str) -> str:
    number = 2
    while find_by_name(sets, f"{name} ({number})") is not None:
        number += 1
    return f"{name} ({number})"


def merge_sets(
    existing: list[ColumnSet], incoming: list[ColumnSet], overwrite: bool
) -> list[ColumnSet]:
    """取り込んだセットを足す。同じ名前は上書き（場所はそのまま）か、別名で末尾に追加。"""
    result = [ColumnSet(s.name, list(s.columns)) for s in existing]
    for column_set in incoming:
        index = find_by_name(result, column_set.name)
        if index is None:
            result.append(ColumnSet(column_set.name, list(column_set.columns)))
        elif overwrite:
            result[index].columns = list(column_set.columns)
        else:
            result.append(ColumnSet(unique_name(result, column_set.name), list(column_set.columns)))
    return result


def find_by_name(sets: list[ColumnSet], name: str) -> int | None:
    return next((i for i, s in enumerate(sets) if s.name == name), None)


def matching_set(sets: list[ColumnSet], priority: list[str]) -> int | None:
    """今の優先列と同じ並びのセットがあれば、その番号（0 始まり）を返す。"""
    return next((i for i, s in enumerate(sets) if s.columns == priority), None)
