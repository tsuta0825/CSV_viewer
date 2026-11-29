"""列セットの管理ダイアログ（名前の変更・削除・並べ替え・今の並びで上書き）。"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from .column_sets import MAX_SHORTCUT_SETS, ColumnSet, find_by_name


def describe_columns(columns: list[str]) -> str:
    return "、".join(columns) if columns else "（優先列なし）"


class ColumnSetsDialog(QDialog):
    def __init__(self, sets: list[ColumnSet], current_priority: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("列セットの管理")
        self.resize(620, 440)
        self._sets = [ColumnSet(s.name, list(s.columns)) for s in sets]
        self._current_priority = list(current_priority)

        intro = QLabel(
            f"上から {MAX_SHORTCUT_SETS} 個までのセットは Ctrl+1〜Ctrl+{MAX_SHORTCUT_SETS} で"
            "切り替えられます。Ctrl+0 で優先列を外します。"
        )
        intro.setWordWrap(True)

        self.list = QListWidget(self)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setWordWrap(True)
        self.list.currentRowChanged.connect(self._update_buttons)

        self.up = QPushButton("上へ")
        self.down = QPushButton("下へ")
        self.rename = QPushButton("名前を変更…")
        self.overwrite = QPushButton("今の並びで上書き")
        self.overwrite.setToolTip("今の優先列: " + describe_columns(self._current_priority))
        self.delete = QPushButton("削除")
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        self.rename.clicked.connect(self._rename)
        self.overwrite.clicked.connect(self._overwrite)
        self.delete.clicked.connect(self._delete)

        side = QVBoxLayout()
        for button in (self.up, self.down, self.rename, self.overwrite):
            button.setAutoDefault(False)
            side.addWidget(button)
        side.addStretch(1)
        self.delete.setAutoDefault(False)
        side.addWidget(self.delete)

        body = QHBoxLayout()
        body.addWidget(self.list, 1)
        body.addLayout(side)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(body, 1)
        layout.addWidget(buttons)

        self._refresh(0 if self._sets else -1)

    def sets(self) -> list[ColumnSet]:
        return [ColumnSet(s.name, list(s.columns)) for s in self._sets]

    def _refresh(self, select: int) -> None:
        self.list.clear()
        for i, column_set in enumerate(self._sets):
            key = f"Ctrl+{i + 1}" if i < MAX_SHORTCUT_SETS else "ショートカットなし"
            self.list.addItem(
                f"{i + 1}. {column_set.name}   [{key}]\n    {describe_columns(column_set.columns)}"
            )
        if self._sets:
            self.list.setCurrentRow(max(0, min(select, len(self._sets) - 1)))
        self._update_buttons()

    def _update_buttons(self, *_args) -> None:
        row = self.list.currentRow()
        has = 0 <= row < len(self._sets)
        self.up.setEnabled(has and row > 0)
        self.down.setEnabled(has and row < len(self._sets) - 1)
        for button in (self.rename, self.delete):
            button.setEnabled(has)
        self.overwrite.setEnabled(has and bool(self._current_priority))

    def _move(self, step: int) -> None:
        row = self.list.currentRow()
        target = row + step
        if 0 <= row < len(self._sets) and 0 <= target < len(self._sets):
            self._sets[row], self._sets[target] = self._sets[target], self._sets[row]
            self._refresh(target)

    def _rename(self) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self._sets):
            return
        name, ok = QInputDialog.getText(
            self, "名前を変更", "セットの名前:", text=self._sets[row].name
        )
        name = name.strip()
        if not ok or not name or name == self._sets[row].name:
            return
        if find_by_name(self._sets, name) is not None:
            QMessageBox.warning(self, "名前を変更", f"「{name}」という名前のセットは既にあります。")
            return
        self._sets[row].name = name
        self._refresh(row)

    def _overwrite(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._sets) and self._current_priority:
            self._sets[row].columns = list(self._current_priority)
            self._refresh(row)

    def _delete(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._sets):
            del self._sets[row]
            self._refresh(row)
