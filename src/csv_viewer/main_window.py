"""メインウィンドウ：フォルダを開く、番号タブ、ツールバー、フィルタ、ステータス表示。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIntValidator, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QTabBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .color_rules_dialog import DEFAULT_RULE_COLOR, ColorRulesDialog, color_icon
from .coloring import ColorRule
from .column_sets import MAX_SHORTCUT_SETS, ColumnSet, find_by_name, matching_set
from .column_sets_dialog import ColumnSetsDialog, describe_columns
from .frozen_view import FrozenTableWidget
from .loader import DELIMITER_NAMES, CsvFileEntry, LoadResult, discover_files, load_csv
from .priority_dialog import PriorityDialog
from .settings import AppSettings
from .table_data import FIXED_COLUMN_COUNT, TableData
from .table_model import CsvTableModel

APP_TITLE = "CSVビュアー"
FILTER_DELAY_MS = 250
# 読み込んだ 1 セルが使うメモリの目安（1200 行×800〜3200 列での実測から。検索用の文字列も含む）。
BYTES_PER_CELL = 60
PLACEHOLDER_TEXT = (
    "ツールバーの「フォルダを開く」（Ctrl+O）を押すか、\n"
    "フォルダをこのウィンドウにドラッグ＆ドロップしてください。\n\n"
    "フォルダ直下の OC_数字.csv を、番号順のタブで表示します。"
)


@dataclass
class TabState:
    """タブ 1 つ分の状態。データを捨てても、ソート・フィルタ・スクロール・列幅は残す。"""

    entry: CsvFileEntry
    result: LoadResult | None = None
    model: CsvTableModel | None = None
    sort_column: int | None = None  # 元の列番号
    sort_descending: bool = False
    filter_text: str = ""
    scroll: tuple[int, int] = (0, 0)
    widths: dict[int, int] | None = None
    last_used: int = 0  # 最後に表示した順番（大きいほど最近）
    # 手でつけた行の色（元の行番号 → "#rrggbb"）。メモリにだけ持ち、再読み込みで消える。
    manual_colors: dict[int, str] = field(default_factory=dict)

    @property
    def cell_count(self) -> int:
        if self.result is None:
            return 0
        return len(self.result.rows) * self.result.column_count

    def discard_model(self) -> None:
        if self.model is not None:
            self.model.deleteLater()
            self.model = None

    def discard_data(self) -> None:
        self.discard_model()
        self.result = None


class MainWindow(QMainWindow):
    def __init__(self, settings: AppSettings | None = None):
        super().__init__()
        self.settings = settings or AppSettings()
        self.folder: Path | None = None
        self.states: list[TabState] = []
        self._current: TabState | None = None
        self._use_counter = 0
        self._last_row_color: str | None = None
        self.color_rules: list[ColorRule] = self.settings.color_rules()
        self.max_cached_cells = self.settings.cache_limit_mb * 1_000_000 // BYTES_PER_CELL

        self.setWindowTitle(APP_TITLE)
        self.setAcceptDrops(True)
        self._build_toolbar()
        self._build_central()
        self._build_shortcuts()

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(FILTER_DELAY_MS)
        self._filter_timer.timeout.connect(self._apply_filter)

        geometry = self.settings.geometry
        if geometry is None or not self.restoreGeometry(geometry):
            self.resize(1200, 760)
        self._update_actions()
        self._refresh_set_combo()

    # ---- 画面の組み立て ----

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("メイン", self)
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(toolbar)

        self.open_action = QAction("フォルダを開く…", self)
        self.open_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_action.setToolTip("フォルダを開く (Ctrl+O)")
        self.open_action.triggered.connect(self.choose_folder)
        toolbar.addAction(self.open_action)

        self.reload_action = QAction("再読み込み", self)
        self.reload_action.setShortcut(QKeySequence("F5"))
        self.reload_action.setToolTip("フォルダを読み直す (F5)")
        self.reload_action.triggered.connect(self.reload)
        toolbar.addAction(self.reload_action)
        toolbar.addSeparator()

        self.columns_action = QAction("列の並び…", self)
        self.columns_action.setToolTip("固定列の右に優先して並べる列を選ぶ")
        self.columns_action.triggered.connect(self.edit_column_order)
        toolbar.addAction(self.columns_action)

        toolbar.addWidget(QLabel(" 列セット: "))
        self.set_combo = QComboBox(self)
        self.set_combo.setMinimumWidth(200)
        self.set_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.set_combo.setPlaceholderText("（未保存の並び）")
        self.set_combo.setToolTip("優先列の並びを切り替える（Ctrl+1〜Ctrl+9、Ctrl+0 で優先列なし）")
        self.set_combo.activated.connect(self._on_set_combo_activated)
        toolbar.addWidget(self.set_combo)

        self.save_set_action = QAction("保存…", self)
        self.save_set_action.setToolTip("今の優先列の並びを、名前を付けて列セットにする")
        self.save_set_action.triggered.connect(self.save_column_set)
        toolbar.addAction(self.save_set_action)

        self.manage_sets_action = QAction("管理…", self)
        self.manage_sets_action.setToolTip("列セットの名前の変更・削除・並べ替え・上書き")
        self.manage_sets_action.triggered.connect(self.manage_column_sets)
        toolbar.addAction(self.manage_sets_action)
        toolbar.addSeparator()

        self.color_rules_action = QAction("色のルール…", self)
        self.color_rules_action.setToolTip("条件に当てはまる行に色をつけるルールを編集する")
        self.color_rules_action.triggered.connect(self.edit_color_rules)
        toolbar.addAction(self.color_rules_action)
        toolbar.addSeparator()

        toolbar.addWidget(QLabel(" フィルタ: "))
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setPlaceholderText("全列から部分一致（大文字小文字は区別しない）  Ctrl+F")
        self.filter_edit.setMinimumWidth(320)
        self.filter_edit.textChanged.connect(self._on_filter_text_changed)
        self.filter_edit.returnPressed.connect(self._flush_filter)
        toolbar.addWidget(self.filter_edit)
        toolbar.addSeparator()

        toolbar.addWidget(QLabel(" 番号へ移動: "))
        self.jump_edit = QLineEdit(self)
        self.jump_edit.setValidator(QIntValidator(0, 999_999_999, self))
        self.jump_edit.setFixedWidth(70)
        self.jump_edit.setPlaceholderText("番号")
        self.jump_edit.setToolTip("番号を入力して Enter")
        self.jump_edit.returnPressed.connect(self._jump_to_number)
        toolbar.addWidget(self.jump_edit)

    def _build_central(self) -> None:
        self.tab_bar = QTabBar(self)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideNone)
        self.tab_bar.setDocumentMode(True)
        self.tab_bar.currentChanged.connect(self._on_tab_changed)

        self.warning_label = QLabel(self)
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet(
            "QLabel { background: rgba(255, 170, 0, 0.18);"
            " border: 1px solid rgba(255, 170, 0, 0.6); padding: 4px 8px; }"
        )
        self.warning_label.hide()

        self.placeholder = QLabel(PLACEHOLDER_TEXT, self)
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setWordWrap(True)

        self.table = FrozenTableWidget(self)
        self.table.headerClicked.connect(self._on_header_clicked)
        self.table.headerContextMenuRequested.connect(self._on_header_menu)
        self.table.extend_cell_menu = self._add_row_color_actions

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self.placeholder)
        self.stack.addWidget(self.table)

        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(4, 4, 4, 0)
        layout.setSpacing(4)
        layout.addWidget(self.tab_bar)
        layout.addWidget(self.warning_label)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.status_label = QLabel(self)
        self.statusBar().addWidget(self.status_label, 1)

    def _build_shortcuts(self) -> None:
        for keys in ("Ctrl+Tab", "Ctrl+PgDown"):
            QShortcut(QKeySequence(keys), self, lambda: self._step_tab(1))
        for keys in ("Ctrl+Shift+Tab", "Ctrl+Backtab", "Ctrl+PgUp"):
            QShortcut(QKeySequence(keys), self, lambda: self._step_tab(-1))
        QShortcut(QKeySequence.StandardKey.Find, self, self._focus_filter)
        for number in range(1, MAX_SHORTCUT_SETS + 1):
            QShortcut(
                QKeySequence(f"Ctrl+{number}"), self, lambda i=number - 1: self.apply_column_set(i)
            )
        QShortcut(QKeySequence("Ctrl+0"), self, self.clear_priority)

    def _update_actions(self) -> None:
        self.reload_action.setEnabled(self.folder is not None)
        has_table = self._current is not None and self._current.model is not None
        self.columns_action.setEnabled(has_table)

    # ---- フォルダ ----

    def choose_folder(self) -> None:
        start = str(self.folder) if self.folder else self.settings.last_folder
        if start and not Path(start).is_dir():
            start = ""
        folder = QFileDialog.getExistingDirectory(self, "フォルダを開く", start)
        if folder:
            self.open_folder(Path(folder))

    def open_folder(self, folder: Path) -> None:
        folder = Path(folder)
        if not folder.is_dir():
            self.statusBar().showMessage(f"フォルダが見つかりません: {folder}", 5000)
            return
        self._flush_filter()
        for state in self.states:
            state.discard_data()
        self._current = None
        self.folder = folder
        self.settings.last_folder = str(folder)
        self.setWindowTitle(f"{APP_TITLE} - {folder}")

        states = [TabState(entry) for entry in discover_files(folder)]
        self._set_states(states, preferred_number=None)
        if not states:
            self.placeholder.setText(
                f"{folder}\n\nこのフォルダの直下に OC_数字.csv が見つかりませんでした。"
            )

    def reload(self) -> None:
        if self.folder is None:
            return
        if not self.folder.is_dir():
            self.statusBar().showMessage(f"フォルダが見つかりません: {self.folder}", 5000)
            return
        self._flush_filter()
        self._save_current_view_state()
        current_number = self._current.entry.number if self._current else None

        old = {state.entry.number: state for state in self.states}
        states = []
        for entry in discover_files(self.folder):
            state = old.pop(entry.number, None)
            if state is None:
                state = TabState(entry)
            else:
                state.entry = entry
                state.discard_data()
                state.manual_colors.clear()  # 手でつけた色は再読み込みで消す
            states.append(state)
        for removed in old.values():
            removed.discard_data()

        self._current = None
        self._set_states(states, preferred_number=current_number)
        if not states:
            self.placeholder.setText(
                f"{self.folder}\n\nこのフォルダの直下に OC_数字.csv が見つかりませんでした。"
            )
        self.statusBar().showMessage(f"再読み込みしました（{len(states)} ファイル）", 4000)

    def _set_states(self, states: list[TabState], preferred_number: int | None) -> None:
        self.states = states
        index = next(
            (i for i, s in enumerate(states) if s.entry.number == preferred_number), 0
        )
        self.tab_bar.blockSignals(True)
        while self.tab_bar.count():
            self.tab_bar.removeTab(0)
        for i, state in enumerate(states):
            self.tab_bar.addTab(str(state.entry.number))
            self.tab_bar.setTabToolTip(i, state.entry.path.name)
        if states:
            self.tab_bar.setCurrentIndex(index)
        self.tab_bar.blockSignals(False)
        self._show_state(states[index] if states else None)

    # ---- タブ ----

    def _on_tab_changed(self, index: int) -> None:
        self._flush_filter()
        self._save_current_view_state()
        self._show_state(self.states[index] if 0 <= index < len(self.states) else None)

    def _step_tab(self, step: int) -> None:
        count = self.tab_bar.count()
        if count:
            self.tab_bar.setCurrentIndex((self.tab_bar.currentIndex() + step) % count)

    def _jump_to_number(self) -> None:
        text = self.jump_edit.text().strip()
        if not text.isdigit():
            return
        number = int(text)
        for i, state in enumerate(self.states):
            if state.entry.number == number:
                self.tab_bar.setCurrentIndex(i)
                self.jump_edit.selectAll()
                return
        self.statusBar().showMessage(f"番号 {number} のファイルはありません", 4000)

    def _save_current_view_state(self) -> None:
        state = self._current
        if state is not None and state.model is not None and self.table.model() is state.model:
            state.scroll = self.table.scroll_position()
            state.widths = self.table.column_widths()

    def _show_state(self, state: TabState | None) -> None:
        self._current = state
        if state is None:
            self.table.set_model(None)
            self.stack.setCurrentWidget(self.placeholder)
            self.warning_label.hide()
            self._set_filter_text("")
            self._update_status()
            self._update_actions()
            return

        self._ensure_model(state)
        self._use_counter += 1
        state.last_used = self._use_counter
        self._evict_old_tabs()
        self.table.set_model(state.model)
        self.table.apply_column_widths(state.widths)
        self._update_sort_indicator()
        self._set_filter_text(state.filter_text)
        self.stack.setCurrentWidget(self.table)

        warnings = state.result.warnings if state.result else []
        self.warning_label.setText("\n".join(f"⚠ {w}" for w in warnings))
        self.warning_label.setVisible(bool(warnings))

        QTimer.singleShot(0, lambda s=state: self._restore_scroll(s))
        self._update_status()
        self._update_actions()

    def _evict_old_tabs(self) -> None:
        """読み込んだデータの合計が上限を超えたら、長く見ていないタブから捨てる。

        今のタブは捨てない。捨てたタブもソート・フィルタ・スクロール・列幅は残り、
        次に開いたときに読み直す。
        """
        loaded = [s for s in self.states if s.result is not None]
        total = sum(s.cell_count for s in loaded)
        for state in sorted(loaded, key=lambda s: s.last_used):
            if total <= self.max_cached_cells:
                break
            if state is self._current:
                continue
            total -= state.cell_count
            state.discard_data()

    def _restore_scroll(self, state: TabState) -> None:
        if self._current is state and self.table.model() is state.model:
            self.table.set_scroll_position(*state.scroll)

    def _ensure_model(self, state: TabState) -> None:
        if state.result is None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                state.result = load_csv(state.entry.path)
            finally:
                QApplication.restoreOverrideCursor()
        if state.model is None:
            result = state.result
            data = TableData(result.rows, result.column_count)
            if state.sort_column is not None and state.sort_column >= data.column_count:
                state.sort_column = None
            model = CsvTableModel(
                data,
                self._priority(),
                self,
                rules=self.color_rules,
                manual_colors=state.manual_colors,
            )
            model.set_view_state(state.sort_column, state.sort_descending, state.filter_text)
            state.model = model

    # ---- ソート ----

    def _on_header_clicked(self, view_column: int) -> None:
        state = self._current
        if state is None or state.model is None:
            return
        source = state.model.source_column(view_column)
        if state.sort_column != source:
            state.sort_column, state.sort_descending = source, False
        elif not state.sort_descending:
            state.sort_descending = True
        else:
            state.sort_column, state.sort_descending = None, False
        state.model.set_view_state(state.sort_column, state.sort_descending, state.filter_text)
        self._update_sort_indicator()
        self._update_status()

    def _update_sort_indicator(self) -> None:
        state = self._current
        if state is None or state.model is None:
            return
        view_column = (
            state.model.view_column(state.sort_column) if state.sort_column is not None else None
        )
        self.table.set_sort_indicator(view_column, state.sort_descending)

    # ---- フィルタ ----

    def _focus_filter(self) -> None:
        self.filter_edit.setFocus()
        self.filter_edit.selectAll()

    def _set_filter_text(self, text: str) -> None:
        self.filter_edit.blockSignals(True)
        self.filter_edit.setText(text)
        self.filter_edit.blockSignals(False)

    def _on_filter_text_changed(self, _text: str) -> None:
        self._filter_timer.start()

    def _flush_filter(self) -> None:
        if self._filter_timer.isActive():
            self._filter_timer.stop()
            self._apply_filter()

    def _apply_filter(self) -> None:
        state = self._current
        if state is None or state.model is None:
            return
        text = self.filter_edit.text()
        if text == state.filter_text:
            return
        state.filter_text = text
        state.model.set_view_state(state.sort_column, state.sort_descending, text)
        self._update_sort_indicator()
        self._update_status()

    # ---- 優先列・列セット ----

    def _priority(self) -> list[str]:
        return self.settings.priority()

    def set_priority(self, names: list[str]) -> None:
        self.settings.set_priority(names)
        for state in self.states:
            if state.model is not None:
                state.model.set_priority(names)
        self._update_sort_indicator()
        self._refresh_set_combo()

    def clear_priority(self) -> None:
        self.set_priority([])
        self.statusBar().showMessage("優先列を外しました", 3000)

    def apply_column_set(self, index: int) -> None:
        sets = self.settings.column_sets()
        if not 0 <= index < len(sets):
            self.statusBar().showMessage(f"{index + 1} 番目の列セットはありません", 3000)
            self._refresh_set_combo()
            return
        column_set = sets[index]
        self.set_priority(list(column_set.columns))
        if self._current is not None and self._current.model is not None:
            columns = self._current.model.table.columns
            missing = [c for c in column_set.columns if c not in columns]
        else:
            missing = []
        message = f"列セット「{column_set.name}」に切り替えました"
        if missing:
            message += f"（このファイルにない列は無視: {'、'.join(missing)}）"
        self.statusBar().showMessage(message, 5000)

    def _on_set_combo_activated(self, combo_index: int) -> None:
        if combo_index == 0:
            self.clear_priority()
        else:
            self.apply_column_set(combo_index - 1)

    def _refresh_set_combo(self) -> None:
        sets = self.settings.column_sets()
        priority = self._priority()
        self.set_combo.blockSignals(True)
        self.set_combo.clear()
        self.set_combo.addItem("優先列なし   Ctrl+0")
        for i, column_set in enumerate(sets):
            key = f"   Ctrl+{i + 1}" if i < MAX_SHORTCUT_SETS else ""
            self.set_combo.addItem(column_set.name + key)
            self.set_combo.setItemData(
                i + 1, describe_columns(column_set.columns), Qt.ItemDataRole.ToolTipRole
            )
        if not priority:
            self.set_combo.setCurrentIndex(0)
        else:
            match = matching_set(sets, priority)
            self.set_combo.setCurrentIndex(-1 if match is None else match + 1)
        self.set_combo.blockSignals(False)
        self.manage_sets_action.setEnabled(bool(sets))

    def save_column_set(self) -> None:
        priority = self._priority()
        if not priority:
            QMessageBox.information(
                self,
                "列セットを保存",
                "優先列が設定されていません。\n「列の並び…」で列を選んでから保存してください。",
            )
            return
        sets = self.settings.column_sets()
        match = matching_set(sets, priority)
        default = sets[match].name if match is not None else f"セット{len(sets) + 1}"
        name, ok = QInputDialog.getText(
            self,
            "列セットを保存",
            f"今の優先列: {describe_columns(priority)}\n\nセットの名前:",
            text=default,
        )
        name = name.strip()
        if not ok or not name:
            return
        index = find_by_name(sets, name)
        if index is not None:
            if sets[index].columns != priority:
                answer = QMessageBox.question(
                    self,
                    "列セットを保存",
                    f"「{name}」は既にあります。今の並びで上書きしますか？",
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
            sets[index].columns = list(priority)
        else:
            sets.append(ColumnSet(name, list(priority)))
            index = len(sets) - 1
        self.settings.set_column_sets(sets)
        self._refresh_set_combo()
        key = f"（Ctrl+{index + 1}）" if index < MAX_SHORTCUT_SETS else ""
        self.statusBar().showMessage(f"列セット「{name}」を保存しました{key}", 4000)

    def manage_column_sets(self) -> None:
        dialog = ColumnSetsDialog(self.settings.column_sets(), self._priority(), self)
        if dialog.exec():
            self.settings.set_column_sets(dialog.sets())
            self._refresh_set_combo()

    def edit_column_order(self) -> None:
        state = self._current
        if state is None or state.model is None:
            return
        columns = state.model.table.columns
        dialog = PriorityDialog(
            columns[FIXED_COLUMN_COUNT:], columns[:FIXED_COLUMN_COUNT], self._priority(), self
        )
        if dialog.exec():
            self.set_priority(dialog.priority())

    def _on_header_menu(self, view_column: int, global_pos: QPoint) -> None:
        state = self._current
        if state is None or state.model is None:
            return
        source = state.model.source_column(view_column)
        name = state.model.table.columns[source]
        priority = self._priority()

        menu = QMenu(self)
        if source < FIXED_COLUMN_COUNT:
            menu.addAction(f"「{name}」は固定列です").setEnabled(False)
        elif name in priority:
            menu.addAction(
                f"「{name}」の優先表示を解除",
                lambda: self.set_priority([n for n in priority if n != name]),
            )
        else:
            menu.addAction(f"「{name}」を左へ優先表示", lambda: self.set_priority(priority + [name]))
        if priority:
            menu.addAction("優先列をすべて解除", lambda: self.set_priority([]))
        menu.addSeparator()
        menu.addAction("列の並び…", self.edit_column_order)
        menu.exec(global_pos)

    # ---- 行の色 ----

    def _add_row_color_actions(self, menu: QMenu, view_rows: list[int]) -> None:
        count = len(view_rows)
        target = f"{count} 行" if count > 1 else "この行"
        if self._last_row_color:
            last = self._last_row_color
            menu.addAction(
                color_icon(last), f"{target}を前回の色で塗る", lambda: self.color_rows(view_rows, last)
            )
        menu.addAction(f"{target}に色をつける…", lambda: self._choose_row_color(view_rows))
        state = self._current
        model = state.model if state else None
        has_manual = model is not None and any(
            model.source_row(r) in model.manual_colors for r in view_rows
        )
        remove = menu.addAction(f"{target}の手動の色を外す", lambda: self.color_rows(view_rows, None))
        remove.setEnabled(has_manual)
        clear_all = menu.addAction("このタブの手動の色をすべて外す", self.clear_manual_colors)
        clear_all.setEnabled(bool(model is not None and model.manual_colors))

    def _choose_row_color(self, view_rows: list[int]) -> None:
        initial = QColor(self._last_row_color or DEFAULT_RULE_COLOR)
        color = QColorDialog.getColor(initial, self, "行の色を選ぶ")
        if color.isValid():
            self.color_rows(view_rows, color.name())

    def color_rows(self, view_rows: list[int], color: str | None) -> None:
        """表示上の行に色をつける（None で外す）。手でつけた色はルールの色より優先。"""
        state = self._current
        if state is None or state.model is None:
            return
        model = state.model
        for view_row in view_rows:
            source = model.source_row(view_row)
            if color is None:
                state.manual_colors.pop(source, None)
            else:
                state.manual_colors[source] = color
        if color is not None:
            self._last_row_color = color
        model.refresh_colors()

    def clear_manual_colors(self) -> None:
        state = self._current
        if state is not None and state.model is not None:
            state.manual_colors.clear()
            state.model.refresh_colors()

    def edit_color_rules(self) -> None:
        state = self._current
        columns = state.model.table.columns if state and state.model else []
        dialog = ColorRulesDialog(self.color_rules, columns, self)
        if dialog.exec():
            self.set_color_rules(dialog.rules())

    def set_color_rules(self, rules: list[ColorRule]) -> None:
        self.color_rules = rules
        self.settings.set_color_rules(rules)
        for state in self.states:
            if state.model is not None:
                state.model.set_rules(rules)

    # ---- ステータス ----

    def _update_status(self) -> None:
        state = self._current
        if state is None or state.model is None or state.result is None:
            self.status_label.setText("")
            return
        model, result = state.model, state.result
        total = model.table.row_count
        rows = (
            f"{model.visible_row_count:,} / {total:,} 行（フィルタ中）"
            if state.filter_text
            else f"{total:,} 行"
        )
        parts = [
            state.entry.path.name,
            rows,
            f"{model.table.column_count} 列",
            result.encoding,
            "区切り: " + DELIMITER_NAMES.get(result.delimiter, result.delimiter),
        ]
        if state.sort_column is not None:
            order = "降順" if state.sort_descending else "昇順"
            parts.append(f"ソート: {model.table.columns[state.sort_column]}（{order}）")
        self.status_label.setText("   |   ".join(parts))

    # ---- ドラッグ＆ドロップ・終了 ----

    def _dropped_folder(self, event) -> Path | None:
        mime = event.mimeData()
        if not mime.hasUrls():
            return None
        for url in mime.urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.is_file():
                    path = path.parent
                if path.is_dir():
                    return path
        return None

    def dragEnterEvent(self, event):
        if self._dropped_folder(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        folder = self._dropped_folder(event)
        if folder is not None:
            event.acceptProposedAction()
            self.open_folder(folder)

    def closeEvent(self, event):
        self.settings.geometry = self.saveGeometry()
        self.settings.sync()
        super().closeEvent(event)
