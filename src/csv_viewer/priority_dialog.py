"""優先列（固定列のすぐ右に並べる列）を選ぶダイアログ。

左の「すべての列」を検索して選び、右の「優先列」に追加する。右の並び順がそのまま表示順になる。
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from .column_names import ColumnNames

_NAME_ROLE = Qt.ItemDataRole.UserRole


class PriorityDialog(QDialog):
    def __init__(
        self,
        columns: list[str],
        fixed: list[str],
        priority: list[str],
        parent=None,
        names: ColumnNames | None = None,
    ):
        """columns: 今のタブの列名（固定列を除く）。fixed: 固定列の列名。priority: 今の設定。

        names: 列の日本語名。あれば「列名（日本語名）」と表示し、日本語名でも検索できる。
        """
        super().__init__(parent)
        self._names = names or ColumnNames()
        self.setWindowTitle("列の並び")
        self.resize(720, 560)
        self._columns = list(dict.fromkeys(columns))
        self._fixed = set(fixed)

        intro = QLabel(
            "左の一覧から列を検索して追加すると、固定列のすぐ右に、右の一覧の順で並びます。"
            "設定は全タブ共通で、その列名がないファイルでは無視されます。"
        )
        intro.setWordWrap(True)
        fixed_label = QLabel(
            "固定列: " + ("、".join(self._label(n) for n in fixed) if fixed else "なし")
        )
        fixed_label.setWordWrap(True)

        # ---- 左: すべての列（検索） ----
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(
            "列名・日本語名で検索（部分一致）  ↑↓で選択、Enterで追加"
        )
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_search)
        self.search.installEventFilter(self)  # Enter は追加に使い、OK を押させない

        self.available = QListWidget(self)
        self.available.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.available.itemDoubleClicked.connect(lambda _item: self._add_selected())
        self.available.installEventFilter(self)
        self.match_label = QLabel(self)

        add = QPushButton("追加 →")
        add.setAutoDefault(False)
        add.clicked.connect(self._add_selected)

        # ---- 右: 優先列（並び順） ----
        self.chosen = QListWidget(self)
        self.chosen.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.chosen.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.chosen.itemDoubleClicked.connect(lambda _item: self._remove_selected())
        self.chosen.installEventFilter(self)

        up = QPushButton("上へ")
        down = QPushButton("下へ")
        remove = QPushButton("← 外す")
        clear = QPushButton("すべて外す")
        for button in (up, down, remove, clear):
            button.setAutoDefault(False)
        up.clicked.connect(lambda: self._move(-1))
        down.clicked.connect(lambda: self._move(1))
        remove.clicked.connect(self._remove_selected)
        clear.clicked.connect(self._clear)

        right_buttons = QHBoxLayout()
        for button in (up, down, remove):
            right_buttons.addWidget(button)
        right_buttons.addStretch(1)
        right_buttons.addWidget(clear)

        grid = QGridLayout()
        grid.addWidget(QLabel("すべての列"), 0, 0)
        grid.addWidget(QLabel("優先列（この順で並ぶ）"), 0, 2)
        grid.addWidget(self.search, 1, 0)
        grid.addWidget(self.available, 2, 0)
        grid.addWidget(self.match_label, 3, 0)
        middle = QVBoxLayout()
        middle.addStretch(1)
        middle.addWidget(add)
        middle.addStretch(1)
        grid.addLayout(middle, 2, 1)
        grid.addWidget(self.chosen, 1, 2, 2, 1)
        grid.addLayout(right_buttons, 3, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(2, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        for button in buttons.buttons():
            button.setAutoDefault(False)
            button.setDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(fixed_label)
        layout.addLayout(grid, 1)
        layout.addWidget(buttons)

        QShortcut(QKeySequence.StandardKey.Find, self, self._focus_search)

        for name in priority:
            if name not in self._fixed and not self._chosen_names().count(name):
                self._append_chosen(name)
        for name in self._columns:
            item = QListWidgetItem(self._label(name))
            item.setData(_NAME_ROLE, name)
            self.available.addItem(item)
        self._refresh_available()
        self._apply_search("")
        self.search.setFocus()

    # ---- 一覧の中身 ----

    def _label(self, name: str) -> str:
        japanese = self._names.lookup(name)
        return f"{name}（{japanese}）" if japanese else name

    def _chosen_names(self) -> list[str]:
        return [self.chosen.item(i).data(_NAME_ROLE) for i in range(self.chosen.count())]

    def _append_chosen(self, name: str) -> None:
        missing = name not in self._columns
        label = self._label(name)
        item = QListWidgetItem(f"{label}（このファイルにはない列）" if missing else label)
        item.setData(_NAME_ROLE, name)
        if missing:
            font = QFont(item.font())
            font.setItalic(True)
            item.setFont(font)
        self.chosen.addItem(item)

    def _refresh_available(self) -> None:
        """優先列に入っている列は、左の一覧で「追加済み」として選べなくする。"""
        chosen = set(self._chosen_names())
        for i in range(self.available.count()):
            item = self.available.item(i)
            name = item.data(_NAME_ROLE)
            if name in chosen:
                item.setText(f"{self._label(name)}（追加済み）")
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            else:
                item.setText(self._label(name))
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

    def _visible_selectable_rows(self) -> list[int]:
        return [
            i
            for i in range(self.available.count())
            if not self.available.item(i).isHidden()
            and self.available.item(i).flags() & Qt.ItemFlag.ItemIsSelectable
        ]

    # ---- 検索 ----

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _apply_search(self, text: str) -> None:
        needle = text.strip().casefold()
        shown = 0
        for i in range(self.available.count()):
            item = self.available.item(i)
            name = item.data(_NAME_ROLE)
            hit = needle in name.casefold() or needle in self._names.lookup(name).casefold()
            item.setHidden(not hit)
            shown += hit
        self.match_label.setText(
            f"{shown} / {self.available.count()} 列" if needle else f"{self.available.count()} 列"
        )
        self._select_first_candidate()

    def _select_first_candidate(self) -> None:
        current = self.available.currentItem()
        if (
            current is not None
            and current.isSelected()
            and not current.isHidden()
            and current.flags() & Qt.ItemFlag.ItemIsSelectable
        ):
            return
        self.available.clearSelection()
        rows = self._visible_selectable_rows()
        if rows:
            self.available.setCurrentRow(rows[0])

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if watched is self.search and key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                self._step_candidate(1 if key == Qt.Key.Key_Down else -1)
                return True
            if watched in (self.search, self.available) and key in (
                Qt.Key.Key_Return,
                Qt.Key.Key_Enter,
            ):
                self._add_selected()
                return True
            if watched is self.chosen and key == Qt.Key.Key_Delete:
                self._remove_selected()
                return True
        return super().eventFilter(watched, event)

    def _step_candidate(self, step: int) -> None:
        rows = self._visible_selectable_rows()
        if not rows:
            return
        current = self.available.currentRow()
        position = rows.index(current) + step if current in rows else 0
        self.available.setCurrentRow(rows[max(0, min(position, len(rows) - 1))])

    # ---- 追加・削除・並べ替え ----

    def _add_selected(self) -> None:
        items = [
            item
            for item in self.available.selectedItems()
            if not item.isHidden() and item.flags() & Qt.ItemFlag.ItemIsSelectable
        ]
        if not items:
            return
        items.sort(key=self.available.row)
        for item in items:
            self._append_chosen(item.data(_NAME_ROLE))
        self.chosen.setCurrentRow(self.chosen.count() - 1)
        self._refresh_available()
        self._select_first_candidate()
        if self.search.text():
            self.search.selectAll()  # 続けて次の列を検索しやすくする

    def _remove_selected(self) -> None:
        rows = sorted((self.chosen.row(i) for i in self.chosen.selectedItems()), reverse=True)
        for row in rows:
            self.chosen.takeItem(row)
        if rows and self.chosen.count():
            self.chosen.setCurrentRow(min(rows[-1], self.chosen.count() - 1))
        self._refresh_available()
        self._apply_search(self.search.text())

    def _move(self, step: int) -> None:
        row = self.chosen.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self.chosen.count():
            return
        item = self.chosen.takeItem(row)
        self.chosen.insertItem(target, item)
        self.chosen.setCurrentRow(target)

    def _clear(self) -> None:
        self.chosen.clear()
        self._refresh_available()
        self._apply_search(self.search.text())

    def priority(self) -> list[str]:
        return self._chosen_names()
