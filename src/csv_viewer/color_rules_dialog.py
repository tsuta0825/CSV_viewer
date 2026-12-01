"""色のルールを編集するダイアログ。

左: ルールの一覧（チェックでオン／オフ、上ほど優先）。右: 選んだルールの名前・色・条件。
"""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .coloring import OPERATOR_VALUE_COUNT, OPERATORS, ColorRule, Condition, text_color_for
from .column_names import ColumnNames

DEFAULT_RULE_COLOR = "#ffd54f"


def color_icon(color: str, size: int = 14) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


class ColorRulesDialog(QDialog):
    def __init__(
        self,
        rules: list[ColorRule],
        columns: list[str],
        parent=None,
        names: ColumnNames | None = None,
    ):
        """rules: 今のルール。columns: 今のタブの列名（列の候補に使う）。

        names: 列の日本語名。あれば候補を「列名（日本語名）」と表示し、日本語名でも絞り込める。
        ルールには列名だけを保存する。
        """
        super().__init__(parent)
        self.setWindowTitle("色のルール")
        self.resize(980, 560)
        self._rules = copy.deepcopy(rules)
        self._columns = list(dict.fromkeys(columns))
        names = names or ColumnNames()
        self._labels = [
            f"{c}（{names.lookup(c)}）" if names.lookup(c) else c for c in self._columns
        ]
        self._label_to_column = dict(zip(self._labels, self._columns))
        self._column_to_label = dict(zip(self._columns, self._labels))
        self._loading = False

        intro = QLabel(
            "条件をすべて満たす行（AND）に、ルールの色をつけます。複数のルールに当てはまる行は、"
            "一覧で上にあるルールの色になります。ルールは全タブ共通で、条件の列がないファイルでは使いません。"
            "手で色をつけた行は、その色が優先されます。"
        )
        intro.setWordWrap(True)

        # ---- 左: ルール一覧 ----
        self.list = QListWidget(self)
        self.list.currentRowChanged.connect(self._show_rule)
        self.list.itemChanged.connect(self._on_item_changed)
        buttons_left = QGridLayout()
        for i, (label, slot) in enumerate(
            [
                ("追加", self._add_rule),
                ("複製", self._duplicate_rule),
                ("上へ", lambda: self._move_rule(-1)),
                ("下へ", lambda: self._move_rule(1)),
                ("削除", self._delete_rule),
            ]
        ):
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.clicked.connect(slot)
            buttons_left.addWidget(button, i // 3, i % 3)
        left = QVBoxLayout()
        left.addWidget(QLabel("ルール（上ほど優先、チェックでオン／オフ）"))
        left.addWidget(self.list, 1)
        left.addLayout(buttons_left)

        # ---- 右: ルールの内容 ----
        self.editor = QGroupBox("ルールの内容", self)
        self.name_edit = QLineEdit()
        self.name_edit.textEdited.connect(self._on_name_edited)
        self.color_button = QPushButton("色を選ぶ…")
        self.color_button.setAutoDefault(False)
        self.color_button.clicked.connect(self._choose_color)
        self.color_sample = QLabel(" サンプル 123 ")
        self.color_sample.setMinimumWidth(120)
        self.color_sample.setAlignment(Qt.AlignmentFlag.AlignCenter)
        color_row = QHBoxLayout()
        color_row.addWidget(self.color_sample)
        color_row.addWidget(self.color_button)
        color_row.addStretch(1)

        form = QFormLayout()
        form.addRow("名前", self.name_edit)
        form.addRow("色", color_row)

        self.conditions_widget = QWidget()
        self.conditions_grid = QGridLayout(self.conditions_widget)
        self.conditions_grid.setColumnStretch(0, 3)
        self.conditions_grid.setColumnStretch(1, 2)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.conditions_widget)
        add_condition = QPushButton("条件を追加")
        add_condition.setAutoDefault(False)
        add_condition.clicked.connect(self._add_condition)
        self.summary = QLabel()
        self.summary.setWordWrap(True)

        editor_layout = QVBoxLayout(self.editor)
        editor_layout.addLayout(form)
        editor_layout.addWidget(QLabel("条件（すべて満たす行に色をつける）"))
        editor_layout.addWidget(scroll, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(add_condition)
        bottom.addStretch(1)
        editor_layout.addLayout(bottom)
        editor_layout.addWidget(self.summary)

        body = QHBoxLayout()
        body.addLayout(left, 2)
        body.addWidget(self.editor, 5)

        dialog_buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        dialog_buttons.accepted.connect(self.accept)
        dialog_buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(body, 1)
        layout.addWidget(dialog_buttons)

        self._refresh_list(0)

    def rules(self) -> list[ColorRule]:
        return copy.deepcopy(self._rules)

    # ---- 一覧 ----

    def _current(self) -> ColorRule | None:
        row = self.list.currentRow()
        return self._rules[row] if 0 <= row < len(self._rules) else None

    def _refresh_list(self, select: int) -> None:
        self._loading = True
        self.list.clear()
        for rule in self._rules:
            item = QListWidgetItem(color_icon(rule.color), rule.name)
            item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            item.setCheckState(Qt.CheckState.Checked if rule.enabled else Qt.CheckState.Unchecked)
            item.setToolTip(rule.describe())
            self.list.addItem(item)
        self._loading = False
        if self._rules:
            self.list.setCurrentRow(max(0, min(select, len(self._rules) - 1)))
        else:
            self._show_rule(-1)

    def _update_current_item(self) -> None:
        rule = self._current()
        item = self.list.currentItem()
        if rule is None or item is None:
            return
        self._loading = True
        item.setText(rule.name)
        item.setIcon(color_icon(rule.color))
        item.setToolTip(rule.describe())
        self._loading = False
        self.summary.setText("この行に色がつきます: " + rule.describe())

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        if self._loading:
            return
        row = self.list.row(item)
        if 0 <= row < len(self._rules):
            self._rules[row].enabled = item.checkState() == Qt.CheckState.Checked

    def _add_rule(self) -> None:
        column = self._columns[0] if self._columns else ""
        self._rules.append(
            ColorRule(f"ルール{len(self._rules) + 1}", DEFAULT_RULE_COLOR, [Condition(column)])
        )
        self._refresh_list(len(self._rules) - 1)
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _duplicate_rule(self) -> None:
        rule = self._current()
        if rule is None:
            return
        clone = copy.deepcopy(rule)
        clone.name = f"{rule.name}のコピー"
        row = self.list.currentRow() + 1
        self._rules.insert(row, clone)
        self._refresh_list(row)

    def _move_rule(self, step: int) -> None:
        row = self.list.currentRow()
        target = row + step
        if 0 <= row < len(self._rules) and 0 <= target < len(self._rules):
            self._rules[row], self._rules[target] = self._rules[target], self._rules[row]
            self._refresh_list(target)

    def _delete_rule(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._rules):
            del self._rules[row]
            self._refresh_list(row)

    # ---- 右側の編集 ----

    def _show_rule(self, row: int) -> None:
        rule = self._rules[row] if 0 <= row < len(self._rules) else None
        self.editor.setEnabled(rule is not None)
        self.name_edit.setText(rule.name if rule else "")
        self._update_color_sample()
        self._rebuild_conditions()
        if rule is not None:
            self.summary.setText("この行に色がつきます: " + rule.describe())
        else:
            self.summary.setText("「追加」でルールを作ってください。")

    def _on_name_edited(self, text: str) -> None:
        rule = self._current()
        if rule is not None:
            rule.name = text.strip() or "ルール"
            self._update_current_item()

    def _choose_color(self) -> None:
        rule = self._current()
        if rule is None:
            return
        color = QColorDialog.getColor(QColor(rule.color), self, "色を選ぶ")
        if color.isValid():
            rule.color = color.name()
            self._update_color_sample()
            self._update_current_item()

    def _update_color_sample(self) -> None:
        rule = self._current()
        if rule is None:
            self.color_sample.setStyleSheet("")
            return
        self.color_sample.setStyleSheet(
            f"QLabel {{ background: {rule.color}; color: {text_color_for(rule.color)};"
            " border: 1px solid palette(mid); padding: 2px; }"
        )

    def _add_condition(self) -> None:
        rule = self._current()
        if rule is None:
            return
        column = rule.conditions[-1].column if rule.conditions else (self._columns[0] if self._columns else "")
        rule.conditions.append(Condition(column))
        self._rebuild_conditions()
        self._update_current_item()

    def _remove_condition(self, condition: Condition) -> None:
        rule = self._current()
        if rule is not None and condition in rule.conditions:
            rule.conditions.remove(condition)
            self._rebuild_conditions()
            self._update_current_item()

    def _rebuild_conditions(self) -> None:
        grid = self.conditions_grid
        while grid.count():
            widget = grid.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        for r in range(grid.rowCount()):
            grid.setRowStretch(r, 0)
        rule = self._current()
        if rule is None:
            return
        for row, condition in enumerate(rule.conditions):
            self._add_condition_row(row, condition)
        grid.setRowStretch(len(rule.conditions), 1)

    def _add_condition_row(self, row: int, condition: Condition) -> None:
        column_box = QComboBox()
        column_box.setEditable(True)
        column_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        column_box.addItems(self._labels)
        column_box.setMaxVisibleItems(20)
        completer = QCompleter(self._labels, column_box)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        column_box.setCompleter(completer)
        column_box.setEditText(self._column_to_label.get(condition.column, condition.column))
        column_box.setToolTip("列名（入力すると、列名・日本語名の部分一致で候補を出す）")

        op_box = QComboBox()
        for op, label, _count in OPERATORS:
            op_box.addItem(label, op)
        op_box.setCurrentIndex(max(0, op_box.findData(condition.op)))

        value = QLineEdit(condition.value)
        value.setPlaceholderText("値")
        tilde = QLabel("〜")
        value2 = QLineEdit(condition.value2)
        value2.setPlaceholderText("上限")
        value2.setFixedWidth(120)
        remove = QPushButton("×")
        remove.setAutoDefault(False)
        remove.setFixedWidth(28)
        remove.setToolTip("この条件を消す")

        def update_value_fields() -> None:
            count = OPERATOR_VALUE_COUNT.get(condition.op, 1)
            value.setVisible(count >= 1)
            tilde.setVisible(count == 2)
            value2.setVisible(count == 2)
            value.setPlaceholderText("下限" if count == 2 else "値")

        def on_column(text: str) -> None:
            condition.column = self._label_to_column.get(text, text).strip()
            self._update_current_item()

        def on_op(_index: int) -> None:
            condition.op = op_box.currentData()
            update_value_fields()
            self._update_current_item()

        def on_value(text: str) -> None:
            condition.value = text
            self._update_current_item()

        def on_value2(text: str) -> None:
            condition.value2 = text
            self._update_current_item()

        column_box.editTextChanged.connect(on_column)
        op_box.currentIndexChanged.connect(on_op)
        value.textEdited.connect(on_value)
        value2.textEdited.connect(on_value2)
        remove.clicked.connect(lambda: self._remove_condition(condition))
        update_value_fields()

        # 「金額　100　以上」のように、列・値・条件の順に並べる。
        grid = self.conditions_grid
        grid.addWidget(column_box, row, 0)
        grid.addWidget(value, row, 1)
        grid.addWidget(tilde, row, 2)
        grid.addWidget(value2, row, 3)
        grid.addWidget(op_box, row, 4)
        grid.addWidget(remove, row, 5)
