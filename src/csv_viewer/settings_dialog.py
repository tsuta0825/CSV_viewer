"""設定画面（メニューの「設定」→「設定…」）。

「表示」タブ: 表の文字サイズ。
「日本語名」タブ: C のソースから列の日本語名を取得する・CSV でインポート／エクスポートする。
「補助 CSV」タブ: 差し込む補助 CSV のファイル名・キー列・見出しと行番号の頭の文字・表示しない列。
「試験パターン」タブ: xlsm のどこから時刻と列名を読むか、比べる時刻の列、塗る色。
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
from .pattern_import import PatternSettings, check_cell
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
        form.addRow("塗る色:", self.pattern_color_button)
        return page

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
