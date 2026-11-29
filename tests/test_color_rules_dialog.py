from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLineEdit

from csv_viewer.color_rules_dialog import ColorRulesDialog
from csv_viewer.coloring import ColorRule, Condition

COLUMNS = ["ID", "都市", "金額"]


def condition_widgets(dialog, row):
    grid = dialog.conditions_grid
    return [grid.itemAtPosition(row, c).widget() for c in range(6)]


def test_add_rule_edit_conditions_and_toggle(app):
    dialog = ColorRulesDialog([], COLUMNS)
    assert not dialog.editor.isEnabled()

    dialog._add_rule()
    dialog.name_edit.setText("高額")
    dialog._on_name_edited("高額")
    column, value, _tilde, value2, op, _remove = condition_widgets(dialog, 0)
    assert isinstance(column, QComboBox) and isinstance(value, QLineEdit)
    column.setEditText("金額")
    op.setCurrentIndex(op.findData("between"))
    value.setText("100")
    value.textEdited.emit("100")
    value2.setText("200")
    value2.textEdited.emit("200")

    dialog._add_condition()
    _c, _v, _t, _v2, op2, _r = condition_widgets(dialog, 1)
    op2.setCurrentIndex(op2.findData("empty"))
    assert not condition_widgets(dialog, 1)[1].isVisibleTo(dialog)  # 値の欄は隠れる

    dialog.list.item(0).setCheckState(Qt.CheckState.Unchecked)

    assert dialog.rules() == [
        ColorRule(
            "高額",
            "#ffd54f",
            [Condition("金額", "between", "100", "200"), Condition("金額", "empty")],
            enabled=False,
        )
    ]


def test_move_duplicate_delete_and_original_untouched(app):
    original = [ColorRule("A", "#111111", [Condition("ID")]), ColorRule("B", "#222222", [])]
    dialog = ColorRulesDialog(original, COLUMNS)

    dialog.list.setCurrentRow(1)
    dialog._move_rule(-1)
    assert [r.name for r in dialog.rules()] == ["B", "A"]
    dialog._duplicate_rule()
    assert [r.name for r in dialog.rules()] == ["B", "Bのコピー", "A"]
    dialog._delete_rule()
    assert [r.name for r in dialog.rules()] == ["B", "A"]

    dialog.list.setCurrentRow(1)
    dialog._remove_condition(dialog.rules and dialog._rules[1].conditions[0])
    assert dialog.rules()[1].conditions == []
    assert original[0].conditions == [Condition("ID")]  # 元のルールは変えない
