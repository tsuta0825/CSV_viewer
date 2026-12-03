"""設定画面（メニューの「設定」→「設定…」）。

「表示」タブ: 表の文字サイズ。
「日本語名」タブ: C のソースから列の日本語名を取得する・CSV でインポート／エクスポートする。
「補助 CSV」タブ: 差し込む補助 CSV のファイル名・キー列・見出しと行番号の頭の文字・表示しない列。
「試験パターン」タブ: xlsm のどこから時刻と列名を読むか、比べる時刻の列、塗る色、特殊な列（値ごとの色）。
「その他」タブ: 読み込むファイル名の形、メモリの上限。
OK を押すまで、ここでの変更はアプリに反映しない。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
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
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .aux_csv import DEFAULT_ROW_PREFIX, AuxSettings, check_aux_file_name
from .column_names import (
    CSourceSpec,
    diff_counts,
    load_c_source,
    load_names_csv,
    save_names_csv,
)
from .loader import DEFAULT_FILE_PATTERN, check_file_pattern, describe_file_pattern
from .pattern_import import (
    DEFAULT_PATTERN_COLOR,
    PatternSettings,
    SpecialColumn,
    check_cell,
    value_key,
)
from .settings import (
    DEFAULT_CACHE_LIMIT_MB,
    MAX_FONT_SIZE,
    MIN_CACHE_LIMIT_MB,
    MIN_FONT_SIZE,
)
from .table_data import show_column_name

C_FILE_FILTER = "C のソース (*.c *.h *.cpp);;すべてのファイル (*)"
CSV_FILE_FILTER = "CSV (*.csv);;すべてのファイル (*)"
DEFAULT_EXPORT_NAME = "日本語名.csv"


class SettingsDialog(QDialog):
    def __init__(
        self,
        font_size: int,
        default_font_size: int,
        c_source_file: str,
        spec: CSourceSpec,
        names: list[tuple[str, str]],
        file_folder: str = "",
        parent=None,
        cache_limit_mb: int = DEFAULT_CACHE_LIMIT_MB,
        file_pattern: str = DEFAULT_FILE_PATTERN,
        aux_settings: AuxSettings | None = None,
        aux_columns: list[str] | None = None,
        main_columns: list[str] | None = None,
        pattern_settings: PatternSettings | None = None,
    ):
        """aux_columns: 今のフォルダの補助 CSV の列名（見つからなければ None）。
        main_columns: 今のタブの列名（メインのキー列の候補）。
        """
        super().__init__(parent)
        self.setWindowTitle("設定")
        self.resize(720, 560)
        self._spec = spec
        self._names = list(names)
        self.file_folder = file_folder  # インポート／エクスポートの最初の場所

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_display_tab(font_size, default_font_size), "表示")
        self.tabs.addTab(self._build_names_tab(c_source_file), "日本語名")
        self.aux_page = self._build_aux_tab(
            aux_settings or AuxSettings(), aux_columns, main_columns or []
        )
        self.tabs.addTab(self.aux_page, "補助 CSV")
        self.pattern_page = self._build_pattern_tab(pattern_settings or PatternSettings(), main_columns or [])
        self.tabs.addTab(self.pattern_page, "試験パターン")
        self.other_page = self._build_other_tab(cache_limit_mb, file_pattern)
        self.tabs.addTab(self.other_page, "その他")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(buttons)
        self._refresh_names()

    # ---- 表示 ----

    def _build_display_tab(self, font_size: int, default_font_size: int) -> QWidget:
        page = QWidget(self)
        self.font_spin = QSpinBox(page)
        self.font_spin.setRange(MIN_FONT_SIZE, MAX_FONT_SIZE)
        self.font_spin.setSuffix(" pt")
        self.font_spin.setValue(font_size)
        reset = QPushButton(f"標準に戻す（{default_font_size} pt）", page)
        reset.setAutoDefault(False)
        reset.clicked.connect(lambda: self.font_spin.setValue(default_font_size))

        row = QHBoxLayout()
        row.addWidget(self.font_spin)
        row.addWidget(reset)
        row.addStretch(1)
        note = QLabel(
            "表のセル・行番号・列見出しの文字サイズです。見ながら変えるときは、"
            "表の上での Ctrl+ホイール、Ctrl++ / Ctrl+-、メニューの「表示」も使えます。"
        )
        note.setWordWrap(True)

        form = QFormLayout(page)
        form.addRow("文字サイズ:", row)
        form.addRow(note)
        return page

    def font_size(self) -> int:
        return self.font_spin.value()

    # ---- 日本語名 ----

    def _build_names_tab(self, c_source_file: str) -> QWidget:
        page = QWidget(self)
        spec = self._spec
        intro = QLabel(
            "C のソースの「型名 配列名[] = { {...}, ... };」から、各要素の決まった位置にある"
            " \"...\" を列名と日本語名として取得します。"
            "取得した日本語名は覚えておくので、C のファイルがなくても表示できます。"
        )
        intro.setWordWrap(True)

        self.struct_edit = QLineEdit(spec.struct_type, page)
        self.array_edit = QLineEdit(spec.array_name, page)
        self.column_field_spin = QSpinBox(page)
        self.japanese_field_spin = QSpinBox(page)
        for spin, value in (
            (self.column_field_spin, spec.column_field),
            (self.japanese_field_spin, spec.japanese_field),
        ):
            spin.setRange(1, 999)
            spin.setValue(value)
            spin.setSuffix(" 番目")
        spec_row = QHBoxLayout()
        for label, widget in (
            ("型名", self.struct_edit),
            ("配列名", self.array_edit),
            ("列名", self.column_field_spin),
            ("日本語名", self.japanese_field_spin),
        ):
            spec_row.addWidget(QLabel(label + ":", page))
            spec_row.addWidget(widget, 1 if isinstance(widget, QLineEdit) else 0)

        self.c_file_edit = QLineEdit(c_source_file, page)
        self.c_file_edit.setPlaceholderText("C のソースファイル（.c）")
        browse = QPushButton("参照…", page)
        browse.clicked.connect(self._choose_c_file)
        self.fetch_button = QPushButton("C ファイルから取得", page)
        self.fetch_button.clicked.connect(self._fetch_from_c_file)
        file_row = QHBoxLayout()
        file_row.addWidget(self.c_file_edit, 1)
        file_row.addWidget(browse)
        file_row.addWidget(self.fetch_button)

        self.search = QLineEdit(page)
        self.search.setPlaceholderText("列名・日本語名で検索（部分一致）")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_search)

        self.table = QTableWidget(0, 2, page)
        self.table.setHorizontalHeaderLabels(["列名", "日本語名"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        self.count_label = QLabel(page)
        self.import_button = QPushButton("日本語名のインポート…", page)
        self.import_button.setToolTip("CSV（1 列目が列名、2 列目が日本語名）から取り込み、一覧を入れ替える")
        self.import_button.clicked.connect(self._choose_import)
        self.export_button = QPushButton("日本語名のエクスポート…", page)
        self.export_button.setToolTip("一覧を CSV に書き出す（Excel で開けます）")
        self.export_button.clicked.connect(self._choose_export)
        bottom = QHBoxLayout()
        bottom.addWidget(self.count_label, 1)
        bottom.addWidget(self.import_button)
        bottom.addWidget(self.export_button)

        self.status = QLabel(page)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        for button in (browse, self.fetch_button, self.import_button, self.export_button):
            button.setAutoDefault(False)

        layout = QVBoxLayout(page)
        layout.addWidget(intro)
        layout.addLayout(spec_row)
        layout.addLayout(file_row)
        layout.addWidget(self.status)
        layout.addWidget(self.search)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)
        return page

    def spec(self) -> CSourceSpec:
        """画面で指定した読み方（空欄の名前は元の値のまま）。"""
        return CSourceSpec(
            struct_type=self.struct_edit.text().strip() or self._spec.struct_type,
            array_name=self.array_edit.text().strip() or self._spec.array_name,
            column_field=self.column_field_spin.value(),
            japanese_field=self.japanese_field_spin.value(),
        )

    def c_source_file(self) -> str:
        return self.c_file_edit.text().strip()

    def names(self) -> list[tuple[str, str]]:
        return list(self._names)

    def _refresh_names(self) -> None:
        self.table.setRowCount(len(self._names))
        for row, (column, japanese) in enumerate(self._names):
            self.table.setItem(row, 0, QTableWidgetItem(column))
            self.table.setItem(row, 1, QTableWidgetItem(japanese))
        self.export_button.setEnabled(bool(self._names))
        self._apply_search(self.search.text())

    def _apply_search(self, text: str) -> None:
        needle = text.strip().casefold()
        shown = 0
        for row, (column, japanese) in enumerate(self._names):
            hit = not needle or needle in column.casefold() or needle in japanese.casefold()
            self.table.setRowHidden(row, not hit)
            shown += hit
        total = len(self._names)
        self.count_label.setText(f"{shown} / {total} 件" if needle else f"{total} 件")

    def _replace_names(self, entries: list[tuple[str, str]], source: str) -> None:
        added, changed, removed = diff_counts(self._names, entries)
        self._names = list(entries)
        self._refresh_names()
        self._show_status(
            f"{source} から {len(entries)} 件を取得しました（追加 {added} 件、変更 {changed} 件、"
            f"削除 {removed} 件）。OK を押すと保存します。"
        )

    def _show_status(self, text: str, error: bool = False) -> None:
        self.status.setStyleSheet("color: #d32f2f;" if error else "")
        self.status.setText(text)

    # ---- その他 ----

    def _build_other_tab(self, cache_limit_mb: int, file_pattern: str) -> QWidget:
        page = QWidget(self)
        self.pattern_edit = QLineEdit(file_pattern, page)
        self.pattern_edit.setPlaceholderText(DEFAULT_FILE_PATTERN)
        self.pattern_edit.textChanged.connect(self._update_pattern_note)
        self.pattern_note = QLabel(page)
        self.pattern_note.setWordWrap(True)
        self._update_pattern_note()
        self.cache_spin = QSpinBox(page)
        self.cache_spin.setRange(MIN_CACHE_LIMIT_MB, 64_000)
        self.cache_spin.setSingleStep(100)
        self.cache_spin.setSuffix(" MB")
        self.cache_spin.setValue(cache_limit_mb)
        note = QLabel(
            "読み込んだ CSV をメモリに残しておく量の目安です。超えると、長く見ていないタブから"
            f"データを捨て、次に開いたときに読み直します（今のタブは捨てません）。標準は {DEFAULT_CACHE_LIMIT_MB} MB。"
        )
        note.setWordWrap(True)
        form = QFormLayout(page)
        form.addRow("読み込むファイル名:", self.pattern_edit)
        form.addRow(self.pattern_note)
        form.addRow("メモリの上限:", self.cache_spin)
        form.addRow(note)
        return page

    def cache_limit_mb(self) -> int:
        return self.cache_spin.value()

    def file_pattern(self) -> str:
        return self.pattern_edit.text().strip() or DEFAULT_FILE_PATTERN

    def _update_pattern_note(self) -> None:
        problem = check_file_pattern(self.file_pattern())
        if problem:
            self.pattern_note.setStyleSheet("color: #d32f2f;")
            self.pattern_note.setText(problem)
            return
        self.pattern_note.setStyleSheet("")
        self.pattern_note.setText(
            f"フォルダ直下の {describe_file_pattern(self.file_pattern())} を番号順のタブで表示します。"
            "# が番号の部分です（例: OC_#.csv、LOG_#.csv、OC_#_result.csv）。大文字小文字は区別しません。"
            f"空欄なら標準の {DEFAULT_FILE_PATTERN}。OK を押すと今のフォルダを読み直します。"
        )

    def accept(self) -> None:
        problem = check_file_pattern(self.file_pattern())
        if problem:
            self.tabs.setCurrentWidget(self.other_page)
            self.pattern_edit.setFocus()
            QMessageBox.warning(self, "設定", f"読み込むファイル名の形が正しくありません。\n{problem}")
            return
        problem = check_aux_file_name(self.aux_file_edit.text())
        if problem:
            self.tabs.setCurrentWidget(self.aux_page)
            self.aux_file_edit.setFocus()
            QMessageBox.warning(self, "設定", f"補助 CSV のファイル名が正しくありません。\n{problem}")
            return
        for edit in (self.time_cell_edit, self.column_cell_edit):
            problem = check_cell(edit.text())
            if problem:
                self.tabs.setCurrentWidget(self.pattern_page)
                edit.setFocus()
                QMessageBox.warning(self, "設定", f"試験パターンのセルの場所が正しくありません。\n{problem}")
                return
        super().accept()

    # ---- 試験パターン ----

    def _build_pattern_tab(self, settings: PatternSettings, main_columns: list[str]) -> QWidget:
        page = QWidget(self)
        intro = QLabel(
            "「行の色」→「試験パターン取り込み…」（または xlsm のドラッグ＆ドロップ）で、xlsm から"
            "時刻と列名を読みます。値が 1 つ以上ある列を優先列として左に並べ、時刻の行に色をつけます。"
            "時刻は時・分・秒だけで比べます（日付は無視し、秒より細かいところは切り捨てます）。",
            page,
        )
        intro.setWordWrap(True)
        self.sheet_edit = QLineEdit(settings.sheet, page)
        self.sheet_edit.setPlaceholderText("空欄ならいちばん左のシート")
        self.time_cell_edit = QLineEdit(settings.time_cell, page)
        self.time_cell_edit.setToolTip("ここから下へ、最初の空欄の手前まで時刻を読む")
        self.column_cell_edit = QLineEdit(settings.column_cell, page)
        self.column_cell_edit.setToolTip("ここから右へ、最初の空欄の手前まで列名を読む")
        self.time_column_combo = self._key_combo(
            page, settings.time_column, main_columns, "空欄なら補助 CSV のメインのキー列と同じ列"
        )
        self._pattern_color = settings.color
        self.pattern_color_button = QPushButton(page)
        self.pattern_color_button.setAutoDefault(False)
        self.pattern_color_button.clicked.connect(self._choose_pattern_color)
        self._show_pattern_color()
        form = QFormLayout(page)
        form.addRow(intro)
        form.addRow("シート名:", self.sheet_edit)
        form.addRow("時刻の先頭のセル:", self.time_cell_edit)
        form.addRow("列名の先頭のセル:", self.column_cell_edit)
        form.addRow("メインの時刻の列:", self.time_column_combo)
        form.addRow("塗る色（標準）:", self.pattern_color_button)
        form.addRow(self._build_special_box(page, settings.special))
        return page

    # ---- 試験パターン: 特殊な列 ----

    def _build_special_box(self, page: QWidget, special: tuple[SpecialColumn, ...]) -> QWidget:
        """特殊な列の一覧（上ほど優先）と、選んだ列の「値 → 色」の表。"""
        box = QWidget(page)
        # [列名, [[値, 色], ...]] の並び。表の中身は選び直すときと OK のときに書き戻す。
        self._specials: list[list] = [[s.column, [list(pair) for pair in s.colors]] for s in special]
        self._special_shown = -1

        note = QLabel(
            "特殊な列（列名で指定）は優先列に入れず、その値ごとに時刻の行の色を変えます。"
            "値がないか、一覧にない値の時刻は標準の色です。上の列ほど優先します。",
            box,
        )
        note.setWordWrap(True)
        self.special_list = QListWidget(box)
        self.special_list.setMaximumHeight(110)
        self.special_list.currentRowChanged.connect(self._show_special)
        buttons = QVBoxLayout()
        for text, slot in (
            ("追加…", self._add_special),
            ("名前を変更…", self._rename_special),
            ("削除", self._delete_special),
            ("上へ", lambda: self._move_special(-1)),
            ("下へ", lambda: self._move_special(1)),
        ):
            button = QPushButton(text, box)
            button.setAutoDefault(False)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        buttons.addStretch(1)
        list_row = QHBoxLayout()
        list_row.addWidget(self.special_list, 1)
        list_row.addLayout(buttons)

        self.special_label = QLabel(box)
        self.special_table = QTableWidget(0, 2, box)
        self.special_table.setHorizontalHeaderLabels(["値", "色（ダブルクリックで変更）"])
        self.special_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.special_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.special_table.verticalHeader().hide()
        self.special_table.setMaximumHeight(150)
        self.special_table.cellDoubleClicked.connect(self._on_special_cell)
        value_buttons = QVBoxLayout()
        self.add_value_button = QPushButton("値を追加", box)
        self.add_value_button.clicked.connect(self._add_special_value)
        self.delete_value_button = QPushButton("値を削除", box)
        self.delete_value_button.clicked.connect(self._delete_special_value)
        for button in (self.add_value_button, self.delete_value_button):
            button.setAutoDefault(False)
            value_buttons.addWidget(button)
        value_buttons.addStretch(1)
        table_row = QHBoxLayout()
        table_row.addWidget(self.special_table, 1)
        table_row.addLayout(value_buttons)

        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(note)
        layout.addLayout(list_row)
        layout.addWidget(self.special_label)
        layout.addLayout(table_row)
        self._refresh_special_list(0 if self._specials else -1)
        return box

    def _refresh_special_list(self, select: int) -> None:
        self.special_list.blockSignals(True)
        self.special_list.clear()
        for column, _pairs in self._specials:
            self.special_list.addItem(show_column_name(column))
        self.special_list.blockSignals(False)
        self._special_shown = -1
        self.special_list.setCurrentRow(select)
        self._show_special(select)

    def _store_special_table(self) -> None:
        """表の中身を、表示している特殊な列に書き戻す。"""
        index = self._special_shown
        if not 0 <= index < len(self._specials):
            return
        pairs = []
        for row in range(self.special_table.rowCount()):
            value = self.special_table.item(row, 0)
            color = self.special_table.item(row, 1)
            pairs.append([value.text() if value else "", color.text() if color else DEFAULT_PATTERN_COLOR])
        self._specials[index][1] = pairs

    def _show_special(self, index: int) -> None:
        if index != self._special_shown:
            self._store_special_table()
        self._special_shown = index
        has = 0 <= index < len(self._specials)
        self.special_table.setRowCount(0)
        self.special_table.setEnabled(has)
        self.add_value_button.setEnabled(has)
        self.delete_value_button.setEnabled(has)
        if not has:
            self.special_label.setText("特殊な列を追加すると、ここで値と色を決められます。")
            return
        column, pairs = self._specials[index]
        self.special_label.setText(f"「{show_column_name(column)}」の値と色")
        for value, color in pairs:
            self._append_special_value(value, color)

    def _append_special_value(self, value: str, color: str) -> None:
        row = self.special_table.rowCount()
        self.special_table.insertRow(row)
        self.special_table.setItem(row, 0, QTableWidgetItem(value))
        color_item = QTableWidgetItem(color)
        color_item.setFlags(color_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self._paint_color_item(color_item, color)
        self.special_table.setItem(row, 1, color_item)

    @staticmethod
    def _paint_color_item(item: QTableWidgetItem, color: str) -> None:
        item.setText(color)
        item.setBackground(QColor(color))
        item.setForeground(QColor("#000000" if QColor(color).lightness() > 128 else "#ffffff"))

    def _on_special_cell(self, row: int, column: int) -> None:
        if column != 1:
            return
        item = self.special_table.item(row, 1)
        color = QColorDialog.getColor(QColor(item.text()), self, "値の色")
        if color.isValid():
            self._paint_color_item(item, color.name())

    def _add_special_value(self) -> None:
        self._append_special_value("", self._pattern_color)
        row = self.special_table.rowCount() - 1
        self.special_table.setCurrentCell(row, 0)
        self.special_table.editItem(self.special_table.item(row, 0))

    def _delete_special_value(self) -> None:
        row = self.special_table.currentRow()
        if row >= 0:
            self.special_table.removeRow(row)

    def _ask_special_name(self, title: str, current: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, "特殊な列の列名（完全一致）:", text=current)
        if not ok or not name.strip():
            return None
        if name != current and any(column == name for column, _pairs in self._specials):
            QMessageBox.information(self, title, f"「{show_column_name(name)}」はもう一覧にあります。")
            return None
        return name

    def _add_special(self) -> None:
        self._store_special_table()
        name = self._ask_special_name("特殊な列を追加")
        if name is None:
            return
        self._specials.append([name, []])
        self._refresh_special_list(len(self._specials) - 1)

    def _rename_special(self) -> None:
        index = self.special_list.currentRow()
        if not 0 <= index < len(self._specials):
            return
        self._store_special_table()
        name = self._ask_special_name("名前を変更", self._specials[index][0])
        if name is None:
            return
        self._specials[index][0] = name
        self._refresh_special_list(index)

    def _delete_special(self) -> None:
        index = self.special_list.currentRow()
        if not 0 <= index < len(self._specials):
            return
        del self._specials[index]
        self._special_shown = -1  # 消した列の表は書き戻さない
        self._refresh_special_list(min(index, len(self._specials) - 1))

    def _move_special(self, step: int) -> None:
        index = self.special_list.currentRow()
        target = index + step
        if not (0 <= index < len(self._specials) and 0 <= target < len(self._specials)):
            return
        self._store_special_table()
        self._specials[index], self._specials[target] = self._specials[target], self._specials[index]
        self._special_shown = -1
        self._refresh_special_list(target)

    def special_columns(self) -> tuple[SpecialColumn, ...]:
        """特殊な列。値が空・同じ値の 2 つ目は捨てる。"""
        self._store_special_table()
        result = []
        for column, pairs in self._specials:
            seen: set[str] = set()
            colors = []
            for value, color in pairs:
                key = value_key(value)
                if key and key not in seen:
                    seen.add(key)
                    colors.append((value, color))
            result.append(SpecialColumn(column, tuple(colors)))
        return tuple(result)

    def _show_pattern_color(self) -> None:
        color = self._pattern_color
        text = "#000000" if QColor(color).lightness() > 128 else "#ffffff"
        self.pattern_color_button.setText(color)
        self.pattern_color_button.setStyleSheet(f"background: {color}; color: {text};")

    def _choose_pattern_color(self) -> None:
        color = QColorDialog.getColor(QColor(self._pattern_color), self, "試験パターンの色")
        if color.isValid():
            self._pattern_color = color.name()
            self._show_pattern_color()

    def pattern_settings(self) -> PatternSettings:
        return PatternSettings(
            sheet=self.sheet_edit.text(),
            time_cell=self.time_cell_edit.text().strip().upper(),
            column_cell=self.column_cell_edit.text().strip().upper(),
            time_column=self._key_name(self.time_column_combo),
            color=self._pattern_color,
            special=self.special_columns(),
        )

    # ---- 補助 CSV ----

    def _build_aux_tab(
        self, settings: AuxSettings, aux_columns: list[str] | None, main_columns: list[str]
    ) -> QWidget:
        page = QWidget(self)
        self.aux_file_edit = QLineEdit(settings.file_name, page)
        self.aux_file_edit.setPlaceholderText("例: event.csv、event_#.csv（空欄なら使わない）")
        self.aux_file_edit.textChanged.connect(self._update_aux_note)
        self.aux_file_note = QLabel(page)
        self.aux_file_note.setWordWrap(True)

        self.main_key_combo = self._key_combo(
            page, settings.main_key, main_columns, "空欄なら補助のキー列と同じ名前の列（なければ 1 列目）"
        )
        self.aux_key_combo = self._key_combo(
            page, settings.aux_key, aux_columns or [], "空欄ならメインのキー列と同じ名前の列（なければ 1 列目）"
        )
        self.header_prefix_edit = QLineEdit(settings.header_prefix, page)
        self.header_prefix_edit.setPlaceholderText("空欄なら列名そのまま（例: [補助] ）")
        self.row_prefix_edit = QLineEdit(settings.row_prefix, page)
        self.row_prefix_edit.setPlaceholderText(f"例: {DEFAULT_ROW_PREFIX}")

        self.aux_columns_list = QListWidget(page)
        self.aux_columns_list.setToolTip("チェックを外した列は表示しない")
        hidden = list(settings.hidden_columns)
        known = list(aux_columns or [])
        for name in known:
            self._append_aux_column(name, shown=name not in hidden, missing=False)
        for name in hidden:
            if name not in known:
                self._append_aux_column(name, shown=False, missing=aux_columns is not None)
        self.hide_edit = QLineEdit(page)
        self.hide_edit.setPlaceholderText("表示しない列名を入れて追加")
        self.hide_edit.returnPressed.connect(self._add_hidden_column)
        add = QPushButton("追加", page)
        add.setAutoDefault(False)
        add.clicked.connect(self._add_hidden_column)
        add_row = QHBoxLayout()
        add_row.addWidget(self.hide_edit, 1)
        add_row.addWidget(add)
        columns_note = QLabel(
            "補助 CSV の列（キー列を除く）は、固定列のすぐ右に並びます。チェックを外した列は表示しません。"
            + (
                ""
                if aux_columns is not None
                else "今のフォルダに補助 CSV が見つからないので、表示しない列名は手で追加してください。"
            ),
            page,
        )
        columns_note.setWordWrap(True)

        intro = QLabel(
            "「補助 CSV を差し込む」（Ctrl+R）で、メインの表の行の間に補助 CSV の行を、キーの値の順で"
            "差し込みます。メインの表は並べ替えません。キーは両方とも数値なら数値の順、"
            "そうでなければ文字列の順で比べます。キーが同じなら補助の行はメインの行の後ろです。",
            page,
        )
        intro.setWordWrap(True)
        form = QFormLayout(page)
        form.addRow(intro)
        form.addRow("ファイル名:", self.aux_file_edit)
        form.addRow(self.aux_file_note)
        form.addRow("メインのキー列:", self.main_key_combo)
        form.addRow("補助のキー列:", self.aux_key_combo)
        form.addRow("見出しの頭の文字:", self.header_prefix_edit)
        form.addRow("行番号の頭の文字:", self.row_prefix_edit)
        form.addRow(columns_note)
        form.addRow(self.aux_columns_list)
        form.addRow(add_row)
        self._update_aux_note()
        return page

    def _key_combo(self, parent, current: str, candidates: list[str], placeholder: str) -> QComboBox:
        combo = QComboBox(parent)
        combo.setEditable(True)
        combo.addItem("", "")
        for name in candidates:  # 前後に空白のある列名は引用符で囲んで見せる（値は列名そのまま）
            combo.addItem(show_column_name(name), name)
        index = combo.findData(current) if current else 0
        if index >= 0:
            combo.setCurrentIndex(index)
        else:
            combo.setEditText(current)
        combo.lineEdit().setPlaceholderText(placeholder)
        combo.setToolTip("列名は完全に一致する列（大文字小文字・前後の空白も区別する）。" + placeholder)
        return combo

    @staticmethod
    def _key_name(combo: QComboBox) -> str:
        """キー列の欄の列名。候補から選んだなら引用符を外した列名、手で書いたならそのまま。"""
        text = combo.currentText()
        index = combo.findText(text)
        if index >= 0:
            return combo.itemData(index) or ""
        return text if text.strip() else ""

    def _append_aux_column(self, name: str, shown: bool, missing: bool) -> None:
        label = show_column_name(name)
        item = QListWidgetItem(f"{label}（補助 CSV にない列）" if missing else label)
        item.setData(Qt.ItemDataRole.UserRole, name)
        item.setFlags(
            Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
        )
        item.setCheckState(Qt.CheckState.Checked if shown else Qt.CheckState.Unchecked)
        if missing:
            font = QFont(item.font())
            font.setItalic(True)
            item.setFont(font)
        self.aux_columns_list.addItem(item)

    def _add_hidden_column(self) -> None:
        name = self.hide_edit.text()
        if not name.strip():
            return
        for i in range(self.aux_columns_list.count()):
            item = self.aux_columns_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == name:
                item.setCheckState(Qt.CheckState.Unchecked)
                break
        else:
            self._append_aux_column(name, shown=False, missing=False)
        self.hide_edit.clear()

    def _update_aux_note(self) -> None:
        name = self.aux_file_edit.text().strip()
        problem = check_aux_file_name(name)
        self.aux_file_note.setStyleSheet("color: #d32f2f;" if problem else "")
        if problem:
            self.aux_file_note.setText(problem)
        elif not name:
            self.aux_file_note.setText("空欄のときは差し込みを使いません。")
        elif "#" in name:
            self.aux_file_note.setText(
                f"開いたフォルダの直下の {name.replace('#', '数字')} を番号の順につなげて、1 つの補助 CSV として使います。"
            )
        else:
            self.aux_file_note.setText(f"開いたフォルダの直下の {name} を使います（大文字小文字は区別しない）。")

    def aux_settings(self) -> AuxSettings:
        hidden = []
        for i in range(self.aux_columns_list.count()):
            item = self.aux_columns_list.item(i)
            if item.checkState() != Qt.CheckState.Checked:
                hidden.append(item.data(Qt.ItemDataRole.UserRole))
        return AuxSettings(
            file_name=self.aux_file_edit.text().strip(),
            main_key=self._key_name(self.main_key_combo),
            aux_key=self._key_name(self.aux_key_combo),
            header_prefix=self.header_prefix_edit.text(),
            row_prefix=self.row_prefix_edit.text(),
            hidden_columns=tuple(hidden),
        )

    # ---- C ファイル ----

    def _start_dir(self, path_text: str = "") -> str:
        if path_text and Path(path_text).parent.is_dir():
            return str(Path(path_text).parent)
        return self.file_folder if self.file_folder and Path(self.file_folder).is_dir() else ""

    def _choose_c_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "C のソースファイルを選ぶ", self._start_dir(self.c_source_file()), C_FILE_FILTER
        )
        if path:
            self.c_file_edit.setText(path)

    def _fetch_from_c_file(self) -> bool:
        text = self.c_source_file()
        if not text:
            self._show_status("C のソースファイルを選んでください。", error=True)
            return False
        path = Path(text)
        try:
            entries = load_c_source(path, self.spec())
        except ValueError as error:
            self._show_status(f"{path.name} から取得できませんでした: {error}", error=True)
            return False
        self._replace_names(entries, path.name)
        return True

    # ---- インポート／エクスポート ----

    def _choose_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "日本語名のインポート", self._start_dir(), CSV_FILE_FILTER
        )
        if path:
            self.import_from(Path(path))

    def _choose_export(self) -> None:
        start = self._start_dir()
        path, _ = QFileDialog.getSaveFileName(
            self,
            "日本語名のエクスポート",
            str(Path(start) / DEFAULT_EXPORT_NAME) if start else DEFAULT_EXPORT_NAME,
            CSV_FILE_FILTER,
        )
        if path:
            self.export_to(Path(path))

    def import_from(self, path: Path) -> bool:
        try:
            entries = load_names_csv(path)
        except ValueError as error:
            self._show_status(f"{path.name} を読み込めませんでした: {error}", error=True)
            return False
        self.file_folder = str(path.parent)
        self._replace_names(entries, path.name)
        return True

    def export_to(self, path: Path) -> bool:
        try:
            save_names_csv(path, self._names)
        except OSError as error:
            QMessageBox.warning(self, "日本語名のエクスポート", f"書き出せませんでした。\n{error}")
            return False
        self.file_folder = str(path.parent)
        self._show_status(f"{len(self._names)} 件を {path} に書き出しました。")
        return True
