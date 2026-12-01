import json

import pytest

from csv_viewer.column_sets import (
    ColumnSet,
    conflicting_names,
    export_text,
    merge_sets,
    parse_import_text,
)


def test_export_then_import_round_trip():
    sets = [ColumnSet("請求", ["金額", "税"]), ColumnSet("空", [])]
    text = export_text(sets)
    assert json.loads(text)["format"] == "csv_viewer.column_sets"
    assert "請求" in text  # 日本語はそのまま書く
    assert parse_import_text(text) == sets


def test_import_accepts_bare_list_and_skips_bad_entries():
    text = '[{"name": "A", "columns": ["x"]}, {"name": ""}, 3, {"name": "A", "columns": ["y"]}]'
    assert parse_import_text(text) == [ColumnSet("A", ["x"])]  # 同じ名前は最初のもの


@pytest.mark.parametrize(
    "text",
    ["not json", '{"format": "other", "sets": []}', '{"sets": "x"}', "[]", '[{"name": ""}]'],
)
def test_import_rejects_invalid(text):
    with pytest.raises(ValueError):
        parse_import_text(text)


def test_merge_overwrite_and_rename():
    existing = [ColumnSet("A", ["x"]), ColumnSet("B", ["y"]), ColumnSet("A (2)", [])]
    incoming = [ColumnSet("A", ["new"]), ColumnSet("C", ["z"])]
    assert conflicting_names(existing, incoming) == ["A"]

    overwritten = merge_sets(existing, incoming, overwrite=True)
    assert overwritten == [
        ColumnSet("A", ["new"]),
        ColumnSet("B", ["y"]),
        ColumnSet("A (2)", []),
        ColumnSet("C", ["z"]),
    ]
    assert existing[0].columns == ["x"]  # 元は変えない

    renamed = merge_sets(existing, incoming, overwrite=False)
    assert [s.name for s in renamed] == ["A", "B", "A (2)", "A (3)", "C"]
    assert renamed[3].columns == ["new"]
