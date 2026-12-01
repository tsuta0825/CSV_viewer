"""変化フィルタの設定ダイアログ：除外リスト（変化を比べない列）を作って選ぶ。

上で除外リストを選び（新規・名前の変更・削除・並べ替え）、下の左右の一覧で中身を決める。
左は今のタブの列と、上の行から値が変わった割合（変化率）。右が除外する列で、
チェックの付いた列だけを保存する。「自動検出」は変化率が基準以上の列を、チェック付きで右に入れる。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .column_names import ColumnNames
from .column_sets import (
    ColumnSet,
    conflicting_names,
    export_text,
    find_by_name,
    merge_sets,
    parse_import_text,
)
from .column_sets_dialog import ask_import_conflict
from .table_data import FIXED_COLUMN_COUNT, TableData

EXCLUDE_FORMAT = "csv_viewer.exclude_sets"
LABEL = "除外リスト"
FILE_FILTER = "除外リスト (*.json);;すべてのファイル (*)"
DEFAULT_EXPORT_NAME = "除外リスト.json"
DEFAULT_THRESHOLD = 90  # %

_NAME_ROLE = Qt.ItemDataRole.UserRole
_SORT_ROLE = Qt.ItemDataRole.UserRole + 1
COL_NUMBER, COL_NAME, COL_JAPANESE, COL_RATE = range(4)


class _SortItem(QTableWidgetItem):
    """_SORT_ROLE の値で並べる（変化率や列番号を数値の順にするため）。"""

    def __lt__(self, other):
        mine, theirs = self.data(_SORT_ROLE), other.data(_SORT_ROLE)
        if mine is not None and theirs is not None:
            return mine < theirs
        return super().__lt__(other)


def format_rate(rate: float) -> str:
    return f"{rate * 100:.1f}%"


class ChangeFilterDialog(QDialog):
    def __init__(
        self,
        sets: list[ColumnSet],
        active_name: str,
        table: TableData | None,
        parent=None,
        file_label: str = "",
        names: ColumnNames | None = None,
        file_folder: str = "",
    ):
        """table: 今のタブの表（列と変化率に使う）。ないときは列の一覧が空になる。"""
        super().__init__(parent)
        self.setWindowTitle("変化フィルタの設定")
        self.resize(920, 620)
        self._names = names or ColumnNames()
        self._sets = [ColumnSet(s.name, list(s.columns)) for s in sets]
        if not self._sets:
            self._sets.append(ColumnSet(f"{LABEL}1"))
        self._index = -1  # 右の一覧に出している除外リスト
        self.file_folder = file_folder

        fixed_count = min(FIXED_COLUMN_COUNT, table.column_count) if table else 0
        self._fixed = table.columns[:fixed_count] if table else []
        self._rates: dict[str, float] = {}
        if table is not None:
            for i in range(fixed_count, table.column_count):
                self._rates.setdefault(table.columns[i], table.change_rate(i))
        self._columns = list(self._rates)

        intro = QLabel(
            "「変化した行だけ」（Ctrl+D）は、すぐ上の行から値が変わった行（と先頭の行）だけを表示します。"
            "ここで選んだ列は、変わっていても比べません。毎回変わる列（時刻・カウンタなど）を入れてください。"
            "除外リストは全タブ共通で、その列名がないファイルでは無視されます。"
        )
        intro.setWordWrap(True)
        fixed_label = QLabel(
            "固定列（いつも比べない）: "
            + ("、".join(self._label(n) for n in self._fixed) if self._fixed else "なし")
        )
        fixed_label.setWordWrap(True)

        # ---- 除外リストの選択 ----
        self.set_combo = QComboBox(self)
        self.set_combo.setMinimumWidth(220)
        self.set_combo.currentIndexChanged.connect(self._on_set_changed)
        self.new_button = QPushButton("新規…")
        self.rename_button = QPushButton("名前を変更…")
        self.delete_button = QPushButton("削除")
        self.up_button = QPushButton("前へ")
        self.down_button = QPushButton("後へ")
        self.new_button.clicked.connect(self._new_set)
        self.rename_button.clicked.connect(self._rename_set)
        self.delete_button.clicked.connect(self._delete_set)
        self.up_button.clicked.connect(lambda: self._move_set(-1))
        self.down_button.clicked.connect(lambda: self._move_set(1))
        set_row = QHBoxLayout()
        set_row.addWidget(QLabel("除外リスト:"))
        set_row.addWidget(self.set_combo, 1)
        for button in (
            self.new_button,
            self.rename_button,
            self.up_button,
            self.down_button,
            self.delete_button,
        ):
            button.setAutoDefault(False)
            set_row.addWidget(button)

        # ---- 左: 今のタブの列と変化率 ----
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("列名・日本語名で検索（部分一致）  Enterで追加")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_search)
        self.search.installEventFilter(self)

        self.available = QTableWidget(0, 4, self)
        self.available.setHorizontalHeaderLabels(["#", "列名", "日本語名", "変化率"])
        self.available.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.available.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.available.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.available.verticalHeader().hide()
        self.available.setWordWrap(False)
        header = self.available.horizontalHeader()
        header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_JAPANESE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_NUMBER, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_RATE, QHeaderView.ResizeMode.ResizeToContents)
        self.available.itemDoubleClicked.connect(lambda _item: self._add_selected())
        self.available.installEventFilter(self)
        self._fill_available(table)
        if not self._names:
            self.available.setColumnHidden(COL_JAPANESE, True)
        self.match_label = QLabel(self)
        self.source_label = QLabel(
            f"変化率は今のタブ（{file_label}）のもの。見出しをクリックで並べ替え。"
            if table is not None
            else "タブを開いていないので、列の一覧と変化率はありません。"
        )
        self.source_label.setWordWrap(True)

        self.threshold = QSpinBox(self)
        self.threshold.setRange(1, 100)
        self.threshold.setValue(DEFAULT_THRESHOLD)
        self.threshold.setSuffix(" %")
        self.detect_button = QPushButton("自動検出 →")
        self.detect_button.setToolTip("変化率が基準以上の列を、チェック付きで右の一覧に入れる")
        self.detect_button.clicked.connect(self.auto_detect)
        detect_row = QHBoxLayout()
        detect_row.addWidget(QLabel("変化率が"))
        detect_row.addWidget(self.threshold)
        detect_row.addWidget(QLabel("以上の列を"))
        detect_row.addWidget(self.detect_button)
        detect_row.addStretch(1)

        self.add_button = QPushButton("追加 →")
        self.add_button.clicked.connect(self._add_selected)

        # ---- 右: 除外する列 ----
        self.excluded = QListWidget(self)
        self.excluded.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.excluded.itemDoubleClicked.connect(lambda _item: self._remove_selected())
        self.excluded.itemChanged.connect(lambda _item: self._refresh_available())
        self.excluded.installEventFilter(self)
        self.remove_button = QPushButton("← 外す")
        self.clear_button = QPushButton("すべて外す")
        self.remove_button.clicked.connect(self._remove_selected)
        self.clear_button.clicked.connect(self._clear)
        self.excluded_label = QLabel(self)
        right_buttons = QHBoxLayout()
        right_buttons.addWidget(self.remove_button)
        right_buttons.addStretch(1)
        right_buttons.addWidget(self.clear_button)
        for button in (self.detect_button, self.add_button, self.remove_button, self.clear_button):
            button.setAutoDefault(False)

        grid = QGridLayout()
        grid.addWidget(QLabel("今のタブの列"), 0, 0)
        grid.addWidget(QLabel("除外する列（チェックの付いた列だけ保存）"), 0, 2)
        grid.addWidget(self.search, 1, 0)
        grid.addWidget(self.available, 2, 0)
        grid.addWidget(self.match_label, 3, 0)
        grid.addWidget(self.source_label, 4, 0)
        grid.addLayout(detect_row, 5, 0)
        middle = QVBoxLayout()
        middle.addStretch(1)
        middle.addWidget(self.add_button)
        middle.addStretch(1)
        grid.addLayout(middle, 2, 1)
        grid.addWidget(self.excluded, 1, 2, 2, 1)
        grid.addWidget(self.excluded_label, 3, 2)
        grid.addLayout(right_buttons, 4, 2)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(2, 2)

        # ---- 下: インポート／エクスポートと OK ----
        self.import_button = QPushButton("インポート…")
        self.import_button.setToolTip("ファイルから除外リストを取り込む")
        self.export_button = QPushButton("エクスポート…")
        self.export_button.setToolTip("すべての除外リストをファイルに書き出す")
        self.import_button.clicked.connect(self._choose_import)
        self.export_button.clicked.connect(self._choose_export)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        for button in buttons.buttons():
            button.setAutoDefault(False)
            button.setDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom = QHBoxLayout()
        for button in (self.import_button, self.export_button):
            button.setAutoDefault(False)
            bottom.addWidget(button)
        bottom.addWidget(self.status, 1)
        bottom.addWidget(buttons)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(set_row)
        layout.addWidget(fixed_label)
        layout.addLayout(grid, 1)
        layout.addLayout(bottom)

        QShortcut(QKeySequence.StandardKey.Find, self, self._focus_search)

        active = find_by_name(self._sets, active_name)
        self._refresh_combo(0 if active is None else active)
        self._apply_search("")
        self.search.setFocus()

    # ---- 結果 ----

    def sets(self) -> list[ColumnSet]:
        self._store_current()
        return [ColumnSet(s.name, list(s.columns)) for s in self._sets]

    def active_name(self) -> str:
        """OK で使う除外リスト（いま選んでいるもの）。"""
        if 0 <= self._index < len(self._sets):
            return self._sets[self._index].name
        return ""

    def accept(self) -> None:
        self._store_current()
        super().accept()

    # ---- 列の表示 ----

    def _label(self, name: str) -> str:
        japanese = self._names.lookup(name)
        return f"{name}（{japanese}）" if japanese else name

    def _fill_available(self, table: TableData | None) -> None:
        if table is None:
            return
        rows = []
        seen = set()
        for i in range(len(self._fixed), table.column_count):
            name = table.columns[i]
            if name in seen:
                continue
            seen.add(name)
            rows.append((i, name))
        self.available.setRowCount(len(rows))
        for row, (number, name) in enumerate(rows):
            rate = self._rates[name]
            cells = [
                (str(number + 1), number),
                (name, name.casefold()),
                (self._names.lookup(name), self._names.lookup(name)),
                (format_rate(rate), rate),
            ]
            for column, (text, key) in enumerate(cells):
                item = _SortItem(text)
                item.setData(_NAME_ROLE, name)
                item.setData(_SORT_ROLE, key)
                if column in (COL_NUMBER, COL_RATE):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.available.setItem(row, column, item)
        self.available.setSortingEnabled(True)
        self.available.sortByColumn(COL_RATE, Qt.SortOrder.DescendingOrder)

    def _row_name(self, row: int) -> str:
        return self.available.item(row, COL_NAME).data(_NAME_ROLE)

    def _excluded_names(self, checked_only: bool = False) -> list[str]:
        names = []
        for i in range(self.excluded.count()):
            item = self.excluded.item(i)
            if checked_only and item.checkState() != Qt.CheckState.Checked:
                continue
            names.append(item.data(_NAME_ROLE))
        return names

    def _append_excluded(self, name: str, checked: bool = True) -> None:
        rate = self._rates.get(name)
        label = self._label(name)
        text = f"{label}（このファイルにはない列）" if rate is None else f"{label}   {format_rate(rate)}"
        item = QListWidgetItem(text)
        item.setData(_NAME_ROLE, name)
        item.setFlags(
            Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
        )
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        if rate is None:
            font = QFont(item.font())
            font.setItalic(True)
            item.setFont(font)
        self.excluded.addItem(item)

    def _refresh_available(self) -> None:
        """右の一覧に入っている列は、左で「除外済み」として灰色にし、選べなくする。"""
        chosen = set(self._excluded_names())
        sorting = self.available.isSortingEnabled()
        self.available.setSortingEnabled(False)
        for row in range(self.available.rowCount()):
            name = self._row_name(row)
            used = name in chosen
            for column in range(self.available.columnCount()):
                item = self.available.item(row, column)
                item.setFlags(
                    Qt.ItemFlag.NoItemFlags
                    if used
                    else Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                )
            name_item = self.available.item(row, COL_NAME)
            name_item.setText(f"{name}（除外済み）" if used else name)
        self.available.setSortingEnabled(sorting)
        checked = len(self._excluded_names(checked_only=True))
        self.excluded_label.setText(f"{checked} 列を除外（一覧に {self.excluded.count()} 列）")

    # ---- 検索 ----

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _apply_search(self, text: str) -> None:
        needle = text.strip().casefold()
        shown = 0
        for row in range(self.available.rowCount()):
            name = self._row_name(row)
            hit = needle in name.casefold() or needle in self._names.lookup(name).casefold()
            self.available.setRowHidden(row, not hit)
            shown += hit
        total = self.available.rowCount()
        self.match_label.setText(f"{shown} / {total} 列" if needle else f"{total} 列")

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if watched in (self.search, self.available) and key in (
                Qt.Key.Key_Return,
                Qt.Key.Key_Enter,
            ):
                self._add_selected()
                return True
            if watched is self.excluded and key == Qt.Key.Key_Delete:
                self._remove_selected()
                return True
        return super().eventFilter(watched, event)

    # ---- 追加・外す・自動検出 ----

    def _selectable_rows(self, rows) -> list[int]:
        return [
            row
            for row in rows
            if not self.available.isRowHidden(row)
            and self.available.item(row, COL_NAME).flags() & Qt.ItemFlag.ItemIsSelectable
        ]

    def _add_selected(self) -> None:
        rows = self._selectable_rows(sorted({i.row() for i in self.available.selectedItems()}))
        if not rows and self.search.text().strip():
            # 検索して Enter したときは、見えている先頭の列を足す。
            rows = self._selectable_rows(range(self.available.rowCount()))[:1]
        if not rows:
            return
        for row in rows:
            self._append_excluded(self._row_name(row))
        self.available.clearSelection()
        self.excluded.setCurrentRow(self.excluded.count() - 1)
        self._refresh_available()
        if self.search.text():
            self.search.selectAll()

    def _remove_selected(self) -> None:
        rows = sorted((self.excluded.row(i) for i in self.excluded.selectedItems()), reverse=True)
        for row in rows:
            self.excluded.takeItem(row)
        if rows and self.excluded.count():
            self.excluded.setCurrentRow(min(rows[-1], self.excluded.count() - 1))
        self._refresh_available()

    def _clear(self) -> None:
        self.excluded.clear()
        self._refresh_available()

    def auto_detect(self) -> list[str]:
        """変化率が基準以上の列を、チェック付きで右の一覧に入れる。入れた（チェックした）列名を返す。"""
        if 0 > self._index:
            return []
        limit = self.threshold.value() / 100
        candidates = [name for name in self._columns if self._rates[name] >= limit - 1e-12]
        candidates.sort(key=lambda n: -self._rates[n])
        present = {self.excluded.item(i).data(_NAME_ROLE): i for i in range(self.excluded.count())}
        added = []
        self.excluded.blockSignals(True)
        for name in candidates:
            if name in present:
                item = self.excluded.item(present[name])
                if item.checkState() != Qt.CheckState.Checked:
                    item.setCheckState(Qt.CheckState.Checked)
                    added.append(name)
            else:
                self._append_excluded(name)
                added.append(name)
        self.excluded.blockSignals(False)
        self._refresh_available()
        if added:
            self.status.setText(
                f"変化率 {self.threshold.value()}% 以上の {len(added)} 列を入れました。"
                "除外しない列はチェックを外してください。"
            )
        else:
            self.status.setText(f"変化率 {self.threshold.value()}% 以上の列で、新しく入れる列はありません。")
        return added

    # ---- 除外リストの切り替え・管理 ----

    def _store_current(self) -> None:
        """右の一覧（チェックの付いた列）を、表示中の除外リストに書き戻す。"""
        if 0 <= self._index < len(self._sets):
            self._sets[self._index].columns = self._excluded_names(checked_only=True)

    def _refresh_combo(self, select: int) -> None:
        self._store_current()
        self._index = -1
        self.set_combo.blockSignals(True)
        self.set_combo.clear()
        for column_set in self._sets:
            self.set_combo.addItem(column_set.name)
        self.set_combo.blockSignals(False)
        if self._sets:
            select = max(0, min(select, len(self._sets) - 1))
            self.set_combo.setCurrentIndex(select)
        self._show_set(select if self._sets else -1)

    def _on_set_changed(self, index: int) -> None:
        self._store_current()
        self._show_set(index)

    def _show_set(self, index: int) -> None:
        self._index = index if 0 <= index < len(self._sets) else -1
        self.excluded.blockSignals(True)
        self.excluded.clear()
        if self._index >= 0:
            for name in self._sets[self._index].columns:
                self._append_excluded(name)
        self.excluded.blockSignals(False)
        self._refresh_available()
        self._update_buttons()

    def _update_buttons(self) -> None:
        has = self._index >= 0
        for widget in (
            self.rename_button,
            self.delete_button,
            self.excluded,
            self.add_button,
            self.remove_button,
            self.clear_button,
        ):
            widget.setEnabled(has)
        self.detect_button.setEnabled(has and bool(self._columns))
        self.up_button.setEnabled(has and self._index > 0)
        self.down_button.setEnabled(has and self._index < len(self._sets) - 1)
        self.export_button.setEnabled(bool(self._sets))

    def _ask_name(self, title: str, text: str) -> str | None:
        name, ok = QInputDialog.getText(self, title, "除外リストの名前:", text=text)
        name = name.strip()
        if not ok or not name:
            return None
        return name

    def _new_set(self) -> None:
        number = len(self._sets) + 1
        while find_by_name(self._sets, f"{LABEL}{number}") is not None:
            number += 1
        name = self._ask_name("除外リストの新規作成", f"{LABEL}{number}")
        if name is None:
            return
        if find_by_name(self._sets, name) is not None:
            QMessageBox.warning(self, "除外リストの新規作成", f"「{name}」という名前は既にあります。")
            return
        self._store_current()
        self._sets.append(ColumnSet(name))
        self._index = -1  # 書き戻しは済んだ
        self._refresh_combo(len(self._sets) - 1)

    def _rename_set(self) -> None:
        if self._index < 0:
            return
        current = self._sets[self._index].name
        name = self._ask_name("名前を変更", current)
        if name is None or name == current:
            return
        if find_by_name(self._sets, name) is not None:
            QMessageBox.warning(self, "名前を変更", f"「{name}」という名前は既にあります。")
            return
        self._sets[self._index].name = name
        self.set_combo.setItemText(self._index, name)

    def _delete_set(self) -> None:
        if self._index < 0:
            return
        index = self._index
        self._index = -1  # 消すリストには書き戻さない
        del self._sets[index]
        self._refresh_combo(index)

    def _move_set(self, step: int) -> None:
        index = self._index
        target = index + step
        if index < 0 or not 0 <= target < len(self._sets):
            return
        self._store_current()
        self._sets[index], self._sets[target] = self._sets[target], self._sets[index]
        self._index = -1
        self._refresh_combo(target)

    # ---- インポート／エクスポート ----

    def _start_path(self, file_name: str = "") -> str:
        folder = self.file_folder if self.file_folder and Path(self.file_folder).is_dir() else ""
        return str(Path(folder) / file_name) if folder and file_name else folder or file_name

    def _choose_export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "除外リストのエクスポート", self._start_path(DEFAULT_EXPORT_NAME), FILE_FILTER
        )
        if path:
            self.export_to(Path(path))

    def _choose_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "除外リストのインポート", self._start_path(), FILE_FILTER
        )
        if path:
            self.import_from(Path(path))

    def export_to(self, path: Path) -> bool:
        self._store_current()
        try:
            path.write_text(export_text(self._sets, EXCLUDE_FORMAT), encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "除外リストのエクスポート", f"書き出せませんでした。\n{error}")
            return False
        self.file_folder = str(path.parent)
        self.status.setText(f"{len(self._sets)} 個の除外リストを書き出しました: {path}")
        return True

    def import_from(self, path: Path) -> bool:
        """取り込んだら True。ダイアログを OK で閉じたときに保存される。"""
        try:
            incoming = parse_import_text(path.read_text(encoding="utf-8-sig"), EXCLUDE_FORMAT, LABEL)
        except (OSError, UnicodeDecodeError, ValueError) as error:
            QMessageBox.warning(self, "除外リストのインポート", f"読み込めませんでした。\n{error}")
            return False
        self.file_folder = str(path.parent)
        self._store_current()
        conflicts = conflicting_names(self._sets, incoming)
        overwrite = False
        if conflicts:
            choice = self._ask_conflict(conflicts)
            if choice is None:
                return False
            overwrite = choice == "overwrite"
        current = self.active_name()
        self._sets = merge_sets(self._sets, incoming, overwrite)
        self._index = -1
        found = find_by_name(self._sets, current)
        self._refresh_combo(0 if found is None else found)
        self.status.setText(
            f"{path.name} から {len(incoming)} 個の除外リストを取り込みました。OK を押すと保存します。"
        )
        return True

    def _ask_conflict(self, names: list[str]) -> str | None:
        return ask_import_conflict(self, "除外リストのインポート", LABEL, names)
