from csv_viewer.coloring import (
    ColorRule,
    Condition,
    evaluate_rules,
    rules_from_json,
    rules_to_json,
    text_color_for,
)
from csv_viewer.table_data import TableData

RAW = [
    ["ID", "都市", "金額", "ステータス", "メモ"],
    ["1", "大阪", "120,000", "キャンセル", ""],
    ["2", "東京", "80000", "完了", "急ぎ"],
    ["3", "大阪", "50000", "完了", "VIP 対応"],
    ["4", "Osaka", "abc", "保留", ""],
]


def table():
    return TableData([list(r) for r in RAW], 5)


def colors(rules):
    return evaluate_rules(table(), rules)


def rule(color, *conditions, enabled=True):
    return ColorRule(color, color, list(conditions), enabled)


def test_string_operators_case_insensitive():
    assert colors([rule("#a", Condition("都市", "equals", " 大阪 "))]) == ["#a", None, "#a", None]
    assert colors([rule("#a", Condition("メモ", "contains", "vip"))]) == [None, None, "#a", None]
    assert colors([rule("#a", Condition("都市", "startswith", "os"))]) == [None, None, None, "#a"]
    assert colors([rule("#a", Condition("メモ", "empty"))]) == ["#a", None, None, "#a"]
    assert colors([rule("#a", Condition("メモ", "not_empty"))]) == [None, "#a", "#a", None]


def test_numeric_operators_skip_non_numbers():
    assert colors([rule("#a", Condition("金額", "ge", "80,000"))]) == ["#a", "#a", None, None]
    assert colors([rule("#a", Condition("金額", "lt", "80000"))]) == [None, None, "#a", None]
    assert colors([rule("#a", Condition("金額", "between", "50000", "100000"))]) == [None, "#a", "#a", None]
    assert colors([rule("#a", Condition("金額", "num_eq", "120000"))]) == ["#a", None, None, None]


def test_and_conditions_and_priority():
    rules = [
        rule("#red", Condition("都市", "equals", "大阪"), Condition("金額", "ge", "100000")),
        rule("#blue", Condition("ステータス", "equals", "完了")),
        rule("#gray", Condition("ID", "not_empty")),
    ]
    assert colors(rules) == ["#red", "#blue", "#blue", "#gray"]


def test_rules_that_cannot_apply_are_skipped():
    rules = [
        rule("#off", Condition("ID", "not_empty"), enabled=False),
        rule("#missing", Condition("ない列", "empty")),
        rule("#bad", Condition("金額", "gt", "たくさん")),
        ColorRule("空", "#none", []),
        rule("#ok", Condition("ステータス", "equals", "保留")),
    ]
    assert colors(rules) == [None, None, None, "#ok"]


def test_text_color_contrast():
    assert text_color_for("#ffff00") == "#000000"
    assert text_color_for("#202060") == "#ffffff"
    assert text_color_for("broken") == "#000000"


def test_json_round_trip_and_broken_values():
    rules = [
        ColorRule("高額", "#ff0000", [Condition("金額", "between", "1", "2"), Condition("都市", "empty")], False)
    ]
    assert rules_from_json(rules_to_json(rules)) == rules
    assert rules_from_json("nope") == []
    loaded = rules_from_json('[{"name": "x", "conditions": [{"column": "a", "op": "???"}]}, 5]')
    assert loaded == [ColorRule("x", "#ffd54f", [], True)]
