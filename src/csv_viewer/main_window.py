"""メインウィンドウ：フォルダを開く、番号タブ、ツールバー、列名フィルタ、ステータス表示。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QGuiApplication,
    QIntValidator,
    QKeySequence,
    QShortcut,
)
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
    QProgressDialog,
    QStackedWidget,
    QTabBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .aux_csv import AuxTable, load_aux, max_key
from .change_filter_dialog import ChangeFilterDialog
from .color_rules_dialog import DEFAULT_RULE_COLOR, ColorRulesDialog, color_icon
from .coloring import ColorRule
from .column_sets import MAX_SHORTCUT_SETS, ColumnSet, find_by_name, matching_set
from .column_names import ColumnNames
from .column_sets_dialog import ColumnSetsDialog, describe_columns
from .combined import CombinedTable, SplitColors, TooLarge, load_and_combine
from .frozen_view import MIN_COLUMN_WIDTH, FrozenTableWidget
from .highlight import tab_bar_style_sheet
from .loader import (
    DELIMITER_NAMES,
    CsvFileEntry,
    LoadResult,
    describe_file_pattern,
    discover_files,
    load_csv,
)
from .pattern_import import (
    PATTERN_SUFFIX,
    ImportedPattern,
    PatternError,
    load_pattern,
    pattern_rows,
    seconds_of_text,
)
from .priority_dialog import PriorityDialog
from .settings import MAX_FONT_SIZE, MIN_FONT_SIZE, AppSettings, WindowGeometry
from .settings_dialog import SettingsDialog

from .table_data import FIXED_COLUMN_COUNT, TableData, duplicate_name_warning
from .table_model import (
    AuxView,
    CsvTableModel,
    build_aux_view,
    main_key_column,
    show_column_name,
)

DEFAULT_FONT_SIZE = 9  # OS の文字サイズが pt で取れなかったとき

APP_TITLE = "CSVビュアー"
FILTER_DELAY_MS = 250
# 読み込んだ 1 セルが使うメモリの目安（1200 行×800〜3200 列での実測から。検索用の文字列も含む）。
BYTES_PER_CELL = 60
def placeholder_text(file_label: str) -> str:
    return (
        "「フォルダを開く…」（Ctrl+O）を押すか、\n"
        "フォルダをこのウィンドウにドラッグ＆ドロップしてください。\n\n"
        f"フォルダ直下の {file_label} を、番号順のタブで表示します。"
    )


@dataclass
class TabState:
    """タブ 1 つ分の状態。データを捨てても、フィルタ・スクロール・列幅は残す。"""

    entry: CsvFileEntry
    result: LoadResult | None = None
    model: CsvTableModel | None = None
    filter_text: str = ""
    scroll: tuple[int, int] = (0, 0)
    widths: dict[int, int] | None = None
    last_used: int = 0  # 最後に表示した順番（大きいほど最近）
    # 手でつけた行の色（元の行番号 → "#rrggbb"）。メモリにだけ持ち、再読み込みで消える。
    # 全部つなげた表では、ファイルごとのタブの色を読み書きする SplitColors。
    manual_colors: dict[int, str] = field(default_factory=dict)
    # 全部つなげた表のときだけ（result には文字コードなどのまとめと警告だけを入れる）。
    combined: CombinedTable | None = None

    @property
    def cell_count(self) -> int:
        if self.combined is not None:
            return self.combined.cell_count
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
        self.combined = None


COMBINED_ENTRY_NAME = "全部のファイル"
EDIT_EXCLUDE_ITEM = "edit"  # ツールバーの「除外:」の、編集の画面を開く項目の印


class CombineWorker(QThread):
    """全ファイルを裏で読んでつなげる。終わったら table（中止なら None）か error を見る。"""

    progressed = Signal(int)  # 読み終えたファイルの数（変化の計算中は、計算し終えた列の数）
    computing = Signal(int)  # 読み終えて、変化の計算を始めた（列の数）

    def __init__(self, items, max_cells: int, limit_mb: int, parent=None):
        super().__init__(parent)
        self.items = items
        self.max_cells = max_cells
        self.limit_mb = limit_mb
        self.table: CombinedTable | None = None
        self.error = ""

    def run(self) -> None:
        try:
            self.table = load_and_combine(
                self.items,
                self.max_cells,
                progress=lambda done, _total: self.progressed.emit(done),
                cancelled=self.isInterruptionRequested,
            )
            # 変化フィルタ・強調をオンにしたときに待たないよう、ここで変化も計算しておく。
            if self.table is not None:
                data = self.table.data
                self.computing.emit(data.column_count)
                if not data.precompute_changes(self.progressed.emit, self.isInterruptionRequested):
                    self.table = None
        except TooLarge as error:
            megabytes = error.args[0] * BYTES_PER_CELL // 1_000_000
            self.error = (
                f"全部つなげると {megabytes:,} MB 以上になり、メモリの上限（{self.limit_mb:,} MB）を"
                "超えるため、つなげませんでした。\n上限は「設定…」の「その他」で上げられます。"
            )
        except Exception as error:  # noqa: BLE001 読み込みの思わぬ失敗でもアプリは止めない
            self.error = f"全部つなげられませんでした: {error}"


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
        self.column_names = ColumnNames(self.settings.column_names())
        self.change_filter_on = False  # 「変化した行だけ」。起動時はいつもオフ
        self.change_highlight_on = False  # 「変化したセルを強調」。起動時はいつもオフ
        self.only_priority_on = False  # 「列セットの列だけ」。起動時はいつもオフ
        self.aux_on = False  # 「補助 CSV を差し込む」。起動時はいつもオフ
        # 「全部つなげて表示」。オン／オフは設定に覚え、次回はフォルダを開いたときにつなげる。
        self.combined_on = self.settings.combine_files
        # つなげた表の状態（列名フィルタ・スクロール・列幅はオフにしても覚えておく）。
        self._combined_state: TabState | None = None
        self._combine_worker: CombineWorker | None = None
        self._combine_progress: QProgressDialog | None = None
        # 取り込んだ試験パターン（xlsm）。アプリを閉じたら消える。
        self._pattern: ImportedPattern | None = None
        self._aux_table: AuxTable | None = None  # 今のフォルダの補助 CSV（読んだら覚える）
        self._aux_loaded = False  # 今のフォルダで補助 CSV を探したか
        # ファイルごとのメインのキーのいちばん大きい値（次のタブに差し込む範囲を決める）。
        self._max_keys: dict[Path, str | None] = {}
        self.max_cached_cells = self.settings.cache_limit_mb * 1_000_000 // BYTES_PER_CELL
        self._pattern_in_use = self.settings.file_pattern
        self.settings.on_conflict = self._ask_settings_conflict
        self.settings.on_reloaded = lambda: QTimer.singleShot(0, self._apply_settings_from_file)
        self.settings.on_error = lambda message: self.statusBar().showMessage(message, 8000)

        self.setWindowTitle(APP_TITLE)
        self.setAcceptDrops(True)
        self._build_menu()
        self._build_toolbar()
        self._build_central()
        self._build_shortcuts()

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(FILTER_DELAY_MS)
        self._filter_timer.timeout.connect(self._apply_filter)

        self._restore_window(self.settings.window)
        self._update_actions()
        self._refresh_set_combo()
        self._refresh_exclude_combo()
        self._update_aux_action()
        if self.settings.problem:
            QTimer.singleShot(0, self._show_settings_problem)

    # ---- 画面の組み立て ----

    def _action(self, text: str, slot, shortcut: str | QKeySequence | None = None, tip: str = "") -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        if tip:
            action.setToolTip(tip)
            action.setStatusTip(tip)
        action.triggered.connect(slot)
        return action

    def _build_menu(self) -> None:
        """メニューバーにはすべての機能を置く（ツールバーはよく使うものだけ）。

        項目名の「\t」の後ろはショートカットの表示だけ。キーは _build_shortcuts で受ける
        （列セットのように数が変わるものや、同じ働きのキーが複数あるもの）。
        """
        bar = self.menuBar()

        # ---- ファイル ----
        self.open_action = self._action(
            "フォルダを開く…", self.choose_folder, QKeySequence.StandardKey.Open,
            f"{describe_file_pattern(self.settings.file_pattern)} が入ったフォルダを開く (Ctrl+O)",
        )
        self.reload_action = self._action(
            "再読み込み", self.reload, "F5", "フォルダを読み直し、増えた・消えたファイルも反映する (F5)"
        )
        file_menu = bar.addMenu("ファイル(&F)")
        file_menu.addAction(self.open_action)
        file_menu.addAction(self.reload_action)
        file_menu.addSeparator()
        file_menu.addAction(self._action("終了", self.close, "Ctrl+Q"))

        # ---- 表示 ----
        view_menu = bar.addMenu("表示(&V)")
        self.zoom_in_action = self._action("文字を大きく\tCtrl++", lambda: self.step_font_size(1))
        self.zoom_out_action = self._action("文字を小さく\tCtrl+-", lambda: self.step_font_size(-1))
        self.zoom_reset_action = self._action("文字サイズを標準に戻す", self.reset_font_size)
        for action in (self.zoom_in_action, self.zoom_out_action, self.zoom_reset_action):
            view_menu.addAction(action)
        view_menu.addSeparator()
        view_menu.addAction(self._action("列名フィルタ\tCtrl+F", self._focus_filter))
        self.change_filter_action = QAction("変化した行だけ", self)
        self.change_filter_action.setShortcut(QKeySequence("Ctrl+D"))
        tip = "すぐ上の行から値が変わった行（と先頭の行）だけを表示する (Ctrl+D)"
        self.change_filter_action.setToolTip(tip)
        self.change_filter_action.setStatusTip(tip)
        self.change_filter_action.setCheckable(True)
        self.change_filter_action.toggled.connect(self.set_change_filter)
        self.change_highlight_action = QAction("変化したセルを強調", self)
        self.change_highlight_action.setShortcut(QKeySequence("Ctrl+Shift+D"))
        tip = (
            "すぐ上の行から値が変わったセルを「変化した行だけ」と同じように強調する。"
            "行は減らさない (Ctrl+Shift+D)"
        )
        self.change_highlight_action.setToolTip(tip)
        self.change_highlight_action.setStatusTip(tip)
        self.change_highlight_action.setCheckable(True)
        self.change_highlight_action.toggled.connect(self.set_change_highlight)
        self.change_settings_action = self._action(
            "除外リストの編集…", self.edit_change_filter,
            tip="変化を比べない列（除外リスト）を作って選ぶ",
        )
        view_menu.addAction(self.change_filter_action)
        view_menu.addAction(self.change_highlight_action)
        view_menu.addAction(self.change_settings_action)
        self.aux_action = QAction("補助 CSV を差し込む", self)
        self.aux_action.setShortcut(QKeySequence("Ctrl+R"))
        self.aux_action.setCheckable(True)
        self.aux_action.toggled.connect(self.set_aux_insert)
        view_menu.addAction(self.aux_action)
        self.combined_action = QAction("全部つなげて表示", self)
        self.combined_action.setShortcut(QKeySequence("Ctrl+Shift+A"))
        tip = "全ファイルを番号の順に縦につなげて 1 つの表にする。タブは隠す (Ctrl+Shift+A)"
        self.combined_action.setToolTip(tip)
        self.combined_action.setStatusTip(tip)
        self.combined_action.setCheckable(True)
        self.combined_action.toggled.connect(self.set_combined)
        view_menu.addAction(self.combined_action)
        view_menu.addSeparator()
        view_menu.addAction(self._action("番号へ移動", self._focus_jump, "Ctrl+G"))
        view_menu.addAction(self._action("次のタブ\tCtrl+Tab", lambda: self._step_tab(1)))
        view_menu.addAction(self._action("前のタブ\tCtrl+Shift+Tab", lambda: self._step_tab(-1)))

        # ---- 列 ----
        column_menu = bar.addMenu("列(&C)")
        self.columns_action = self._action(
            "列の並び…", self.edit_column_order, tip="固定列の右に優先して並べる列を選ぶ"
        )
        column_menu.addAction(self.columns_action)
        self.only_priority_action = QAction("列セットの列だけ", self)
        self.only_priority_action.setShortcut(QKeySequence("Ctrl+E"))
        tip = "固定列と今の優先列（列セット）だけを表示し、残りの列を隠す (Ctrl+E)"
        self.only_priority_action.setToolTip(tip)
        self.only_priority_action.setStatusTip(tip)
        self.only_priority_action.setCheckable(True)
        self.only_priority_action.toggled.connect(self.set_only_priority)
        column_menu.addAction(self.only_priority_action)
        self.set_menu = column_menu.addMenu("列セット")
        self.save_set_action = self._action(
            "今の並びを列セットに保存…", self.save_column_set,
            tip="今の優先列の並びに名前を付けて列セットにする",
        )
        self.manage_sets_action = self._action(
            "列セットの管理…", self.manage_column_sets,
            tip="列セットの名前の変更・削除・並べ替え・上書き・インポート／エクスポート",
        )
        column_menu.addAction(self.save_set_action)
        column_menu.addAction(self.manage_sets_action)

        # ---- 行の色 ----
        color_menu = bar.addMenu("行の色(&R)")
        self.color_rules_action = self._action(
            "色のルール…", self.edit_color_rules, tip="条件に当てはまる行に色をつけるルールを編集する"
        )
        self.clear_colors_action = self._action(
            "このタブの手動の色をすべて外す", self.clear_manual_colors
        )
        self.import_pattern_action = self._action(
            "試験パターン取り込み…", self.choose_test_pattern,
            tip="試験パターン（xlsm）の列を優先列にし、時刻の行に色をつける。xlsm のドラッグ＆ドロップでも取り込める",
        )
        self.clear_pattern_action = self._action("試験パターンの色を外す", self.clear_test_pattern)
        color_menu.addAction(self.color_rules_action)
        color_menu.addAction(self.clear_colors_action)
        color_menu.addSeparator()
        color_menu.addAction(self.import_pattern_action)
        color_menu.addAction(self.clear_pattern_action)
        color_menu.aboutToShow.connect(self._update_actions)

        # ---- 設定 ----
        settings_menu = bar.addMenu("設定(&S)")
        self.settings_action = self._action(
            "設定…", self.open_settings, "Ctrl+,", "文字サイズ・列の日本語名・メモリの上限 (Ctrl+,)"
        )
        settings_menu.addAction(self.settings_action)
        settings_menu.addSeparator()
        settings_menu.addAction(self._action(
            "設定ファイルを開く", self.open_settings_file,
            tip="設定ファイル（TOML）をメモ帳などで開く。直したら「設定ファイルを読み直す」",
        ))
        settings_menu.addAction(self._action(
            "設定ファイルを読み直す", self.reload_settings_file,
            tip="手で直した設定ファイルと日本語名のファイルを読み直して反映する",
        ))

        # ---- ヘルプ ----
        help_menu = bar.addMenu("ヘルプ(&H)")
        help_menu.addAction(self._action("操作とショートカットの一覧", self.show_shortcuts, "F1"))

    def _build_toolbar(self) -> None:
        """表を見ながらよく使うものだけを置く。"""
        toolbar = QToolBar("メイン", self)
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(toolbar)

        toolbar.addAction(self.open_action)
        toolbar.addAction(self.reload_action)
        toolbar.addSeparator()

        toolbar.addAction(self.columns_action)
        toolbar.addWidget(QLabel(" 列セット: "))
        self.set_combo = QComboBox(self)
        self.set_combo.setMinimumWidth(200)
        self.set_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.set_combo.setPlaceholderText("（未保存の並び）")
        self.set_combo.setToolTip("優先列の並びを切り替える（Ctrl+1〜Ctrl+9、Ctrl+0 で優先列なし）")
        self.set_combo.activated.connect(self._on_set_combo_activated)
        toolbar.addWidget(self.set_combo)
        toolbar.addAction(self.only_priority_action)
        toolbar.addSeparator()

        toolbar.addWidget(QLabel(" 列名: "))
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setPlaceholderText("列名・日本語名で列を絞り込む  Ctrl+F")
        self.filter_edit.setMinimumWidth(220)
        self.filter_edit.textChanged.connect(self._on_filter_text_changed)
        self.filter_edit.returnPressed.connect(self._flush_filter)
        toolbar.addWidget(self.filter_edit)
        toolbar.addSeparator()

        toolbar.addAction(self.change_filter_action)
        toolbar.addAction(self.change_highlight_action)
        toolbar.addWidget(QLabel(" 除外: "))
        self.exclude_combo = QComboBox(self)
        self.exclude_combo.setMinimumWidth(160)
        self.exclude_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.exclude_combo.setToolTip(
            "変化した行だけ・変化したセルの強調で比べない列（除外リスト）を選ぶ。"
            "いちばん下の「除外リストを編集…」で作る・直す"
        )
        self.exclude_combo.activated.connect(self._on_exclude_combo_activated)
        toolbar.addWidget(self.exclude_combo)
        toolbar.addSeparator()
        toolbar.addAction(self.aux_action)
        toolbar.addAction(self.combined_action)
        toolbar.addSeparator()

        toolbar.addWidget(QLabel(" 番号へ移動: "))
        self.jump_edit = QLineEdit(self)
        self.jump_edit.setValidator(QIntValidator(0, 999_999_999, self))
        self.jump_edit.setFixedWidth(70)
        self.jump_edit.setPlaceholderText("番号")
        self.jump_edit.setToolTip("番号を入力して Enter (Ctrl+G)")
        self.jump_edit.returnPressed.connect(self._jump_to_number)
        toolbar.addWidget(self.jump_edit)
    def _build_central(self) -> None:
        self.tab_bar = QTabBar(self)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideNone)
        self.tab_bar.setDocumentMode(True)
        self.tab_bar.setStyleSheet(tab_bar_style_sheet())
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_color_scheme_changed)
        self.tab_bar.currentChanged.connect(self._on_tab_changed)

        self.warning_label = QLabel(self)
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet(
            "QLabel { background: rgba(255, 170, 0, 0.18);"
            " border: 1px solid rgba(255, 170, 0, 0.6); padding: 4px 8px; }"
        )
        self.warning_label.hide()

        self.placeholder = QLabel(placeholder_text(self.file_label), self)
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setWordWrap(True)

        self.table = FrozenTableWidget(self)
        self.table.headerContextMenuRequested.connect(self._on_header_menu)
        self.table.extend_cell_menu = self._add_row_color_actions
        self.table.zoomRequested.connect(self.step_font_size)
        self.default_font_size = round(self.table.font_point_size()) or DEFAULT_FONT_SIZE
        if self.default_font_size < 1:
            self.default_font_size = DEFAULT_FONT_SIZE
        self.font_size = self.settings.font_size or self.default_font_size
        self.table.set_font_point_size(self.font_size)
        self.zoom_reset_action.setText(f"文字サイズを標準に戻す（{self.default_font_size} pt）")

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
        # 全部つなげた表で、今のセルがどのファイルの何行目か。
        self.location_label = QLabel(self)
        self.statusBar().addPermanentWidget(self.location_label)
        self.location_label.hide()
        self.table.currentRowChanged.connect(lambda _row: self._update_location())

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
        # 日本語キーボードでは + が Shift+; なので、Ctrl+; でも大きくできるようにする。
        for keys in ("Ctrl++", "Ctrl+=", "Ctrl+;", "Ctrl+Shift+;"):
            QShortcut(QKeySequence(keys), self, lambda: self.step_font_size(1))
        for keys in ("Ctrl+-", "Ctrl+Shift+-"):
            QShortcut(QKeySequence(keys), self, lambda: self.step_font_size(-1))

    # ---- ヘルプ ----

    SHORTCUTS = [
        ("ファイル", [("Ctrl+O", "フォルダを開く"), ("F5", "再読み込み"), ("Ctrl+Q", "終了")]),
        (
            "表示",
            [
                ("Ctrl++ / Ctrl+; / Ctrl+ホイール上", "文字を大きく"),
                ("Ctrl+- / Ctrl+ホイール下", "文字を小さく"),
                ("Ctrl+F", "列名フィルタ欄へ（列名・日本語名に含む列だけを表示）"),
                ("Ctrl+D", "変化した行だけ表示（オン／オフ）"),
                ("Ctrl+Shift+D", "変化したセルを強調（オン／オフ。行は減らさない）"),
                ("Ctrl+R", "補助 CSV を差し込む（オン／オフ）"),
                ("Ctrl+Shift+A", "全部つなげて表示（オン／オフ）"),
                ("Ctrl+G", "番号へ移動の欄へ（全部つなげて表示中は、そのファイルの先頭の行へ）"),
                ("Ctrl+Tab / Ctrl+PgDn", "次のタブ（全部つなげて表示中は、次のファイルの先頭の行へ）"),
                ("Ctrl+Shift+Tab / Ctrl+PgUp", "前のタブ（全部つなげて表示中は、前のファイルの先頭の行へ）"),
            ],
        ),
        (
            "列",
            [
                ("Ctrl+1〜Ctrl+9", "列セットを切り替え（上から 9 個）"),
                ("Ctrl+0", "優先列なし"),
                ("Ctrl+E", "列セットの列だけ表示（オン／オフ）"),
                ("列見出しを右クリック", "優先表示に追加・解除"),
            ],
        ),
        (
            "表",
            [
                ("Ctrl+C", "選択範囲をタブ区切りでコピー"),
                ("Ctrl+A", "すべて選択"),
                ("行番号をクリック", "行を選択（Ctrl / Shift で複数）"),
                ("セルを右クリック", "セルのコピー、行に色をつける"),
                ("xlsm をドロップ", "試験パターン取り込み（列を優先列にし、時刻の行に色をつける）"),
            ],
        ),
        ("設定", [("Ctrl+,", "設定画面"), ("F1", "この一覧")]),
    ]

    def shortcuts_html(self) -> str:
        parts = []
        for group, rows in self.SHORTCUTS:
            parts.append(f"<h4 style=\"margin:8px 0 2px 0\">{group}</h4><table cellspacing=\"0\" cellpadding=\"2\">")
            parts.extend(
                f"<tr><td style=\"padding-right:16px\"><b>{key}</b></td><td>{what}</td></tr>"
                for key, what in rows
            )
            parts.append("</table>")
        return "".join(parts)

    def show_shortcuts(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("操作とショートカットの一覧")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(self.shortcuts_html())
        box.exec()

    # ---- 設定画面・日本語名 ----

    def column_label(self, name: str) -> str:
        """メニューなどに出す列名。日本語名があれば「列名（日本語名）」。"""
        japanese = self.column_names.lookup(name)
        return f"{name}（{japanese}）" if japanese else name

    def open_settings(self) -> None:
        dialog = SettingsDialog(
            font_size=self.font_size,
            default_font_size=self.default_font_size,
            c_source_file=self.settings.c_source_file,
            spec=self.settings.c_source_spec(),
            cache_limit_mb=self.settings.cache_limit_mb,
            file_pattern=self.settings.file_pattern,
            aux_settings=self.settings.aux_settings(),
            pattern_settings=self.settings.pattern_settings(),
            aux_columns=self._aux_columns_for_settings(),
            main_columns=(
                self._current.model.table.columns[:FIXED_COLUMN_COUNT]
                if self._current is not None and self._current.model is not None
                else []
            ),
            names=self.column_names.entries,
            file_folder=self.settings.sets_file_folder or self.settings.last_folder,
            parent=self,
        )
        accepted = dialog.exec()
        if dialog.file_folder:
            self.settings.sets_file_folder = dialog.file_folder
        if not accepted:
            return
        self.set_font_size(dialog.font_size())
        self.settings.c_source_file = dialog.c_source_file()
        self.settings.set_c_source_spec(dialog.spec())
        if dialog.cache_limit_mb() != self.settings.cache_limit_mb:
            self.settings.cache_limit_mb = dialog.cache_limit_mb()
            self.max_cached_cells = self.settings.cache_limit_mb * 1_000_000 // BYTES_PER_CELL
            if not self._check_combined_limit():
                self._evict_old_tabs()
        if dialog.names() != self.column_names.entries:
            self.set_column_names(dialog.names())
        if dialog.file_pattern() != self.settings.file_pattern:
            self.set_file_pattern(dialog.file_pattern())
        if dialog.aux_settings() != self.settings.aux_settings():
            self.set_aux_settings(dialog.aux_settings())
        if dialog.pattern_settings() != self.settings.pattern_settings():
            self.settings.set_pattern_settings(dialog.pattern_settings())
            self._apply_pattern_all()

    @property
    def file_label(self) -> str:
        """画面に出すファイル名の形（例: OC_数字.csv）。"""
        return describe_file_pattern(self.settings.file_pattern)

    def set_file_pattern(self, pattern: str) -> None:
        """読み込むファイル名の形を変え、今のフォルダをすぐ読み直す。"""
        self.settings.file_pattern = pattern
        self._pattern_in_use = self.settings.file_pattern
        self.open_action.setToolTip(f"{self.file_label} が入ったフォルダを開く (Ctrl+O)")
        self.open_action.setStatusTip(self.open_action.toolTip())
        if self.folder is None:
            self.placeholder.setText(placeholder_text(self.file_label))
        else:
            self.reload()

    def set_column_names(self, entries: list[tuple[str, str]]) -> None:
        """日本語名の一覧を入れ替え、全タブの見出しに反映して保存する。"""
        self.column_names = ColumnNames(list(entries))
        self.settings.set_column_names(self.column_names.entries)
        for model in self._models():
            model.set_names(self.column_names)

    def _all_states(self) -> list[TabState]:
        """ファイルごとのタブと、全部つなげた表の状態。"""
        if self._combined_state is None:
            return list(self.states)
        return self.states + [self._combined_state]

    def _models(self) -> list[CsvTableModel]:
        return [state.model for state in self._all_states() if state.model is not None]

    # ---- 文字サイズ ----

    def step_font_size(self, step: int) -> None:
        self.set_font_size(self.font_size + step)

    def reset_font_size(self) -> None:
        self.set_font_size(self.default_font_size)

    def set_font_size(self, size: int) -> None:
        """表の文字サイズを変える（範囲外は端で止める）。列幅は文字サイズの比で全タブ伸び縮みさせる。"""
        size = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, int(size)))
        old = self.table.font_point_size()
        if size == old:
            return
        self._save_current_view_state()
        ratio = size / old if old > 0 else 1.0
        for state in self._all_states():
            if state.widths:
                state.widths = {
                    column: max(MIN_COLUMN_WIDTH, round(width * ratio))
                    for column, width in state.widths.items()
                }
        self.table.set_font_point_size(size)
        if self._current is not None and self.table.model() is self._current.model:
            self.table.apply_column_widths(self._current.widths)
        self.font_size = size
        self.settings.font_size = size
        self.statusBar().showMessage(f"文字サイズ: {size} pt", 2000)

    def _update_actions(self) -> None:
        self.reload_action.setEnabled(self.folder is not None)
        has_table = self._current is not None and self._current.model is not None
        self.columns_action.setEnabled(has_table)
        self.clear_colors_action.setEnabled(has_table and bool(self._current.manual_colors))
        self.clear_pattern_action.setEnabled(self._pattern is not None)
        self._sync_combined_action()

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
        self._save_current_view_state()
        self.table.set_model(None)
        for state in self.states:
            state.discard_data()
        self._drop_combined_data()
        self._current = None
        self.folder = folder
        # 中止・上限超えでその場はオフに戻っていても、覚えている設定がオンならまたつなげる。
        self.combined_on = self.settings.combine_files
        self.tab_bar.setVisible(not self.combined_on)
        self._forget_aux()
        self.settings.last_folder = str(folder)
        self.setWindowTitle(f"{APP_TITLE} - {folder}")

        states = [TabState(entry) for entry in discover_files(folder, self.settings.file_pattern)]
        self._set_states(states, preferred_number=None)
        if not states:
            self.placeholder.setText(
                f"{folder}\n\nこのフォルダの直下に {self.file_label} が見つかりませんでした。"
            )

    def reload(self) -> None:
        if self.folder is None:
            return
        if not self.folder.is_dir():
            self.statusBar().showMessage(f"フォルダが見つかりません: {self.folder}", 5000)
            return
        self._flush_filter()
        self._save_current_view_state()
        index = self.tab_bar.currentIndex()  # 全部つなげて表示中も、隠れたタブの位置は残っている
        current_number = self.states[index].entry.number if 0 <= index < len(self.states) else None
        self._forget_aux()

        old = {state.entry.number: state for state in self.states}
        states = []
        for entry in discover_files(self.folder, self.settings.file_pattern):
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
                f"{self.folder}\n\nこのフォルダの直下に {self.file_label} が見つかりませんでした。"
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
        if self.combined_on:
            # 全部つなげて表示中は、読み直してつなげ直す（終わるまで表は空）。
            self._current = None
            self.table.set_model(None)
            self._drop_combined_data()
            if states:
                self._start_combine()
            else:
                self._combine_failed("")
            return
        self._show_state(states[index] if states else None)

    # ---- タブ ----

    def _on_color_scheme_changed(self, *_args) -> None:
        """Windows のライト／ダークが切り替わったら強調の色も合わせる。"""
        self.tab_bar.setStyleSheet(tab_bar_style_sheet())
        for model in self._models():
            model.refresh_theme()
        self.table.left.viewport().update()
        self.table.right.viewport().update()

    def _on_tab_changed(self, index: int) -> None:
        self._flush_filter()
        self._save_current_view_state()
        self._show_state(self.states[index] if 0 <= index < len(self.states) else None)

    def _step_tab(self, step: int) -> None:
        if self.combined_on:
            self._step_file(step)
            return
        count = self.tab_bar.count()
        if count:
            self.tab_bar.setCurrentIndex((self.tab_bar.currentIndex() + step) % count)

    def _jump_to_number(self) -> None:
        text = self.jump_edit.text().strip()
        if not text.isdigit():
            return
        number = int(text)
        if self.combined_on:
            self._jump_to_file(number)
            return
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
        self._sync_view(state)
        self._use_counter += 1
        state.last_used = self._use_counter
        self._evict_old_tabs()
        self.table.set_model(state.model)
        self.table.apply_column_widths(state.widths)
        self._set_filter_text(state.filter_text)
        self.stack.setCurrentWidget(self.table)

        warnings = list(state.result.warnings) if state.result else []
        # つなげた表は、同じ名前の列の警告もファイルごとに warnings に入れてある。
        duplicate = (
            duplicate_name_warning(state.model.table.columns)
            if state.model and state.combined is None
            else None
        )
        if duplicate:
            warnings.append(duplicate)
        self.warning_label.setText("\n".join(f"⚠ {w}" for w in warnings))
        self.warning_label.setVisible(bool(warnings))

        QTimer.singleShot(0, lambda s=state: self._restore_scroll(s))
        self._update_status()
        self._update_actions()

    def _evict_old_tabs(self) -> None:
        """読み込んだデータの合計が上限を超えたら、長く見ていないタブから捨てる。

        今のタブは捨てない。捨てたタブもフィルタ・スクロール・列幅は残り、
        次に開いたときに読み直す。
        """
        loaded = [s for s in self.states if s.result is not None]
        total = sum(s.cell_count for s in loaded)
        if self._combined_state is not None:  # つなげた表は捨てない（その分ほかのタブを捨てる）
            total += self._combined_state.cell_count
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
        if state.combined is not None:
            if state.model is None:
                self._build_combined_model(state)
            return
        if state.result is None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                state.result = load_csv(state.entry.path)
            finally:
                QApplication.restoreOverrideCursor()
        if state.model is None:
            result = state.result
            data = TableData(result.rows, result.column_count)
            model = CsvTableModel(
                data,
                self._priority(),
                self,
                rules=self.color_rules,
                manual_colors=state.manual_colors,
                names=self.column_names,
            )
            model.set_priority(self._priority(), self.only_priority_on)
            model.set_view(state.filter_text, self._change_excluded(), self._highlight_excluded())
            state.model = model
            self._apply_pattern(model)

    # ---- フィルタ ----

    def _focus_jump(self) -> None:
        self.jump_edit.setFocus()
        self.jump_edit.selectAll()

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
        state.model.set_view(text, self._change_excluded(), self._highlight_excluded())
        self._update_status()

    # ---- 変化フィルタ ----

    def _change_excluded(self) -> frozenset[str] | None:
        """変化フィルタがオフなら None。オンなら、使う除外リストの列名（除外なしなら空）。"""
        if not self.change_filter_on:
            return None
        return self._active_excluded()

    def _highlight_excluded(self) -> frozenset[str] | None:
        """変化したセルの強調がオフなら None。オンなら、使う除外リストの列名（変化フィルタと同じ）。"""
        if not self.change_highlight_on:
            return None
        return self._active_excluded()

    def _active_excluded(self) -> frozenset[str]:
        """使っている除外リストの列名（除外なしなら空）。"""
        sets = self.settings.exclude_sets()
        index = find_by_name(sets, self.settings.active_exclude_set)
        return frozenset(sets[index].columns) if index is not None else frozenset()

    def _sync_view(self, state: TabState) -> None:
        """タブのモデルの列と行の選び方を、今の列名フィルタと変化フィルタに合わせる。"""
        model = state.model
        if model is None:
            return
        excluded = self._change_excluded()
        highlight = self._highlight_excluded()
        aux_changed = not self._aux_matches(model)
        view_changed = (
            model.filter_text != state.filter_text
            or model.change_excluded != excluded
            or model.highlight_excluded != highlight
        )
        if not view_changed and not aux_changed:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if view_changed:
                model.set_view(state.filter_text, excluded, highlight)
            if aux_changed:
                model.set_aux(self._aux_view_for(model))
        finally:
            QApplication.restoreOverrideCursor()

    def _apply_change_filter(self) -> None:
        """今のタブにすぐ反映する（ほかのタブは開いたときに合わせる）。"""
        self._flush_filter()
        state = self._current
        if state is not None:
            self._sync_view(state)  # 列幅は表が引き継ぐ
        self._update_status()

    def set_change_filter(self, on: bool) -> None:
        on = bool(on)
        if self.change_filter_action.isChecked() != on:
            self.change_filter_action.blockSignals(True)
            self.change_filter_action.setChecked(on)
            self.change_filter_action.blockSignals(False)
        if on == self.change_filter_on:
            return
        self.change_filter_on = on
        self._apply_change_filter()

    def set_change_highlight(self, on: bool) -> None:
        """変化したセルの強調のオン／オフ。比べ方は変化フィルタと同じ（除外リストも同じ）で、行は減らさない。"""
        on = bool(on)
        if self.change_highlight_action.isChecked() != on:
            self.change_highlight_action.blockSignals(True)
            self.change_highlight_action.setChecked(on)
            self.change_highlight_action.blockSignals(False)
        if on == self.change_highlight_on:
            return
        self.change_highlight_on = on
        self._apply_change_filter()

    def set_active_exclude_set(self, name: str) -> None:
        self.settings.active_exclude_set = name
        self._refresh_exclude_combo()
        self._apply_change_filter()

    def _on_exclude_combo_activated(self, combo_index: int) -> None:
        if self.exclude_combo.itemData(combo_index) == EDIT_EXCLUDE_ITEM:
            self._refresh_exclude_combo()  # 選んでいた除外リストの表示に戻してから開く
            self.edit_change_filter()
            return
        sets = self.settings.exclude_sets()
        if combo_index <= 0 or combo_index > len(sets):
            self.set_active_exclude_set("")
        else:
            self.set_active_exclude_set(sets[combo_index - 1].name)

    def _refresh_exclude_combo(self) -> None:
        sets = self.settings.exclude_sets()
        active = find_by_name(sets, self.settings.active_exclude_set)
        self.exclude_combo.blockSignals(True)
        self.exclude_combo.clear()
        self.exclude_combo.addItem("除外なし")
        self.exclude_combo.setItemData(0, "固定列のほかは全列を比べる", Qt.ItemDataRole.ToolTipRole)
        for i, exclude_set in enumerate(sets):
            self.exclude_combo.addItem(exclude_set.name)
            self.exclude_combo.setItemData(
                i + 1,
                f"{len(exclude_set.columns)} 列を比べない: " + describe_columns(exclude_set.columns),
                Qt.ItemDataRole.ToolTipRole,
            )
        self.exclude_combo.insertSeparator(self.exclude_combo.count())
        self.exclude_combo.addItem("除外リストを編集…", EDIT_EXCLUDE_ITEM)
        self.exclude_combo.setCurrentIndex(0 if active is None else active + 1)
        self.exclude_combo.blockSignals(False)

    def edit_change_filter(self) -> None:
        state = self._current
        table = state.model.table if state is not None and state.model is not None else None
        if table is not None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                table.column_changes()  # 変化率の計算（初回だけ時間がかかる）
            finally:
                QApplication.restoreOverrideCursor()
        dialog = ChangeFilterDialog(
            self.settings.exclude_sets(),
            self.settings.active_exclude_set,
            table,
            self,
            file_label=state.entry.path.name if state is not None else "",
            names=self.column_names,
            file_folder=self.settings.sets_file_folder,
        )
        if dialog.exec() != ChangeFilterDialog.DialogCode.Accepted:
            return
        self.settings.set_exclude_sets(dialog.sets())
        if dialog.file_folder:
            self.settings.sets_file_folder = dialog.file_folder
        self.set_active_exclude_set(dialog.active_name())

    # ---- 補助 CSV の差し込み ----

    def _forget_aux(self) -> None:
        """補助 CSV を次に使うときに読み直させる（フォルダを開いた・F5・設定の変更）。"""
        self._aux_table = None
        self._aux_loaded = False
        self._max_keys.clear()

    def _ensure_aux(self) -> AuxTable | None:
        if not self._aux_loaded and self.folder is not None:
            file_name = self.settings.aux_settings().file_name
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self._aux_table = load_aux(self.folder, file_name) if file_name else None
            finally:
                QApplication.restoreOverrideCursor()
            self._aux_loaded = True
        return self._aux_table

    def _aux_columns_for_settings(self) -> list[str] | None:
        """設定画面に出す補助 CSV の列名（今のフォルダに補助 CSV がなければ None）。"""
        if self.folder is None or not self.settings.aux_settings().file_name:
            return None
        aux = self._ensure_aux()
        return list(aux.columns) if aux is not None else None

    def _aux_matches(self, model: CsvTableModel) -> bool:
        """モデルの差し込みが、今の設定（オン／オフ・補助 CSV・設定）と同じなら True。"""
        if not self.aux_on:
            return model.aux is None
        aux = model.aux
        if self._aux_loaded and self._aux_table is None:
            return aux is None  # 補助 CSV が見つからない
        return (
            aux is not None
            and self._aux_loaded
            and aux.table is self._aux_table
            and aux.settings == self.settings.aux_settings()
        )

    def _aux_view_for(self, model: CsvTableModel) -> AuxView | None:
        if not self.aux_on:
            return None
        aux = self._ensure_aux()
        if aux is None:
            return None
        combined = self._combined_state
        if combined is not None and combined.model is model:
            # つなげた表にはタブに分けずに全部の行を差し込む。
            return build_aux_view(model.table, aux, self.settings.aux_settings(), to_end=True)
        index = next((i for i, s in enumerate(self.states) if s.model is model), None)
        if index is None:
            return build_aux_view(model.table, aux, self.settings.aux_settings())
        return build_aux_view(
            model.table,
            aux,
            self.settings.aux_settings(),
            after=self._previous_max_key(index),
            to_end=index == len(self.states) - 1,
        )

    def _previous_max_key(self, index: int) -> str | None:
        """前のタブのいちばん大きいキー。キーがないタブは飛ばしてさらに前を見る。最初のタブなら None。"""
        for state in reversed(self.states[:index]):
            found = self._max_key_of(state)
            if found is not None:
                return found
        return None

    def _max_key_of(self, state: TabState) -> str | None:
        """そのタブのメインのキーのいちばん大きい値。読んでいないファイルは読むが、値だけ覚えてデータは持たない。"""
        path = state.entry.path
        if path not in self._max_keys:
            if state.model is not None:
                data = state.model.table
            else:
                result = state.result if state.result is not None else load_csv(path)
                data = TableData(result.rows, result.column_count)
            column = main_key_column(data, self.settings.aux_settings())
            self._max_keys[path] = (
                max_key([row[column] for row in data.rows]) if column is not None else None
            )
        return self._max_keys[path]

    def _update_aux_action(self) -> None:
        file_name = self.settings.aux_settings().file_name
        self.aux_action.setEnabled(bool(file_name))
        tip = (
            f"開いたフォルダの {file_name.replace('#', '数字')} の行を、キーの順にメインの表の間に差し込む (Ctrl+R)"
            if file_name
            else "補助 CSV のファイル名を「設定…」の「補助 CSV」タブで決めると使えます (Ctrl+R)"
        )
        self.aux_action.setToolTip(tip)
        self.aux_action.setStatusTip(tip)
        self.aux_action.blockSignals(True)
        self.aux_action.setChecked(self.aux_on)
        self.aux_action.blockSignals(False)

    def set_aux_insert(self, on: bool) -> None:
        """補助 CSV の差し込みのオン／オフ。ファイル名を決めていなければオンにしない。"""
        on = bool(on) and bool(self.settings.aux_settings().file_name)
        if on == self.aux_on:
            self._update_aux_action()
            return
        self.aux_on = on
        self._update_aux_action()
        self._apply_change_filter()

    def set_aux_settings(self, value) -> None:
        self.settings.set_aux_settings(value)
        self._forget_aux()
        self._apply_pattern_all()  # 試験パターンの時刻の列は、空欄なら補助 CSV のキー列と同じ
        if not value.file_name:
            self.aux_on = False
        self._update_aux_action()
        self._apply_change_filter()

    def _aux_status(self, model: CsvTableModel) -> str:
        if not self.aux_on:
            return ""
        file_name = self.settings.aux_settings().file_name.replace("#", "数字")
        if self._aux_table is None:
            return f"差し込みなし: {file_name} が見つかりません"
        if model.aux is None:
            return ""
        if model.aux.problem:
            return f"差し込みなし: {model.aux.problem}"
        aux = model.aux
        main_name = show_column_name(model.table.columns[aux.main_key])
        aux_name = show_column_name(aux.table.columns[aux.aux_key])
        text = f"補助 {model.aux_row_count:,} 行を差し込み（キー: {main_name} ← {aux_name}）"
        if self._aux_table.warnings:
            text += "（⚠ " + "／".join(self._aux_table.warnings) + "）"
        return text

    # ---- 試験パターン ----

    def choose_test_pattern(self) -> None:
        start = self.settings.sets_file_folder or self.settings.last_folder
        if start and not Path(start).is_dir():
            start = ""
        path, _ = QFileDialog.getOpenFileName(
            self, "試験パターン取り込み", start, "試験パターン (*.xlsm)"
        )
        if path:
            self.settings.sets_file_folder = str(Path(path).parent)
            self.import_test_pattern(Path(path))

    def import_test_pattern(self, path: Path) -> bool:
        """xlsm を読み、列を優先列にして（列セットには足さない）、時刻の行に色をつける。"""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            pattern = load_pattern(Path(path), self.settings.pattern_settings())
        except PatternError as error:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "試験パターン取り込み", str(error))
            return False
        QApplication.restoreOverrideCursor()
        self._pattern = pattern
        self.set_priority(list(pattern.columns))  # 一時的な列セット（ツールバーは「未保存の並び」）
        self._apply_pattern_all()
        self._update_actions()
        self._update_status()
        message = (
            f"試験パターン {pattern.path.name} を取り込みました: "
            f"列 {len(pattern.columns):,} 個・時刻 {len(pattern.times):,} 個"
        )
        if self.folder is None:
            message += "（フォルダを開くと色をつけます）"
        special = pattern.special_summary(self.settings.pattern_settings())
        if special:
            message += "   " + "／".join(special)
        self.statusBar().showMessage(message, 15000)
        if pattern.warnings:
            box = QMessageBox(
                QMessageBox.Icon.Information,
                "試験パターン取り込み",
                "取り込みましたが、読めなかったセルがあります。\n\n" + "\n".join(pattern.warnings[:20]),
                parent=self,
            )
            box.setModal(False)
            box.show()
        return True

    def clear_test_pattern(self) -> None:
        self._pattern = None
        self._apply_pattern_all()
        self._update_actions()
        self._update_status()
        self.statusBar().showMessage("試験パターンの色を外しました", 3000)

    def _pattern_time_column(self, data: TableData) -> int | None:
        """試験パターンと比べる時刻の列。設定が空欄なら補助 CSV のキー列と同じ列。"""
        name = self.settings.pattern_settings().time_column
        if name:
            return data.column_index(name)
        return main_key_column(data, self.settings.aux_settings())

    def _apply_pattern(self, model: CsvTableModel) -> None:
        """試験パターンの時刻の行を塗る。色は特殊な列の値ごとの色か、標準の色。"""
        if self._pattern is None:
            if model.pattern_rows:
                model.set_pattern({})
            return
        times = pattern_rows(model.table, self._pattern_time_column(model.table), self._pattern.time_set)
        colors = self._pattern.time_colors(self.settings.pattern_settings())
        model.set_pattern({row: colors[time] for row, time in times.items()})

    def _apply_pattern_all(self) -> None:
        for model in self._models():
            self._apply_pattern(model)
        if self._current is not None:
            self._update_status()

    def _pattern_status(self, model: CsvTableModel) -> str:
        """ステータスバーに出す、この表で当てはまった試験パターンの時刻の数。"""
        pattern = self._pattern
        if pattern is None:
            return ""
        column = self._pattern_time_column(model.table)
        if column is None:
            name = self.settings.pattern_settings().time_column
            return f"試験パターン: 時刻の列 {show_column_name(name)} がありません"
        matched = {seconds_of_text(model.table.rows[row][column]) for row in model.pattern_rows}
        return f"試験パターン: 時刻 {len(matched):,} / {len(pattern.time_set):,} 個が当てはまる"

    # ---- 全部つなげて表示 ----

    def _sync_combined_action(self) -> None:
        self.combined_action.blockSignals(True)
        self.combined_action.setChecked(self.combined_on)
        self.combined_action.blockSignals(False)
        # フォルダを開く前でもオンにしておける（開いたときにつなげる）。
        self.combined_action.setEnabled(self.combined_on or bool(self.states) or self.folder is None)

    def set_combined(self, on: bool) -> None:
        """全ファイルを 1 つの表にする（オン）か、ファイルごとのタブに戻す（オフ）。"""
        on = bool(on) and (bool(self.states) or self.folder is None)
        if on == self.combined_on:
            self._sync_combined_action()
            return
        if self.folder is None:  # まだフォルダを開いていなければ、覚えるだけ
            self.combined_on = on
            self.settings.combine_files = on
            self._sync_combined_action()
            return
        self._flush_filter()
        self._save_current_view_state()
        self.combined_on = on
        self.settings.combine_files = on  # 自分で切り替えたときだけ覚える（中止・上限超えでは変えない）
        self._sync_combined_action()
        if on:
            self._start_combine()
        else:
            self._cancel_combine()
            self._leave_combined()

    def _leave_combined(self) -> None:
        """つなげた表のデータを捨て、タブを出して直前のタブに戻る。"""
        self.table.set_model(None)
        self._drop_combined_data()
        self.tab_bar.show()
        index = self.tab_bar.currentIndex()
        self._current = None
        self._show_state(self.states[index] if 0 <= index < len(self.states) else None)

    def _drop_combined_data(self) -> None:
        if self._combined_state is not None:
            if self.table.model() is self._combined_state.model:
                self.table.set_model(None)
            self._combined_state.discard_data()

    def _start_combine(self) -> None:
        """裏で全ファイルを読んでつなげる。進み具合と「中止」の画面を出す。"""
        self._cancel_combine()
        items = [(state.entry, state.result) for state in self.states]
        worker = CombineWorker(items, self.max_cached_cells, self.settings.cache_limit_mb, self)
        progress = QProgressDialog("ファイルを読み込んでつなげています…", "中止", 0, len(items), self)
        progress.setWindowTitle("全部つなげて表示")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(300)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        progress.canceled.connect(worker.requestInterruption)
        worker.progressed.connect(progress.setValue)
        worker.computing.connect(self._on_combine_computing)
        # 受け手を self（メインのスレッド）のメソッドにして、終わりの知らせをメインのスレッドで受ける。
        worker.finished.connect(self._on_combine_finished)
        self._combine_worker = worker
        self._combine_progress = progress
        worker.start()

    def _on_combine_computing(self, columns: int) -> None:
        progress = self._combine_progress
        if progress is not None and self.sender() is self._combine_worker:
            progress.setLabelText("上の行からの変化を計算しています…")
            progress.setRange(0, max(1, columns))
            progress.setValue(0)

    def _close_progress(self) -> None:
        if self._combine_progress is not None:
            self._combine_progress.canceled.disconnect()
            self._combine_progress.close()
            self._combine_progress.deleteLater()
            self._combine_progress = None

    def _cancel_combine(self) -> None:
        """読み込み中なら止めて、終わるのを待つ（結果は使わない）。"""
        worker = self._combine_worker
        self._combine_worker = None
        self._close_progress()
        if worker is not None:
            worker.requestInterruption()
            worker.wait()
            worker.deleteLater()

    def wait_for_combine(self) -> None:
        """読み込みが終わって表に出るまで待つ（テスト用）。"""
        while self._combine_worker is not None:
            self._combine_worker.wait(20)
            QApplication.processEvents()

    def _on_combine_finished(self) -> None:
        worker = self._combine_worker
        if worker is None or not worker.isFinished():
            return  # 止めた読み込み（_cancel_combine で片付け済み）
        self._combine_worker = None
        self._close_progress()
        worker.deleteLater()
        if not self.combined_on:
            return
        if worker.error:
            self._combine_failed(worker.error)
        elif worker.table is None:
            self._combine_failed("")  # 中止
        else:
            self._show_combined(worker.table)

    def _combine_failed(self, message: str) -> None:
        """つなげられなかった・中止した。オフに戻し、ファイルごとのタブに戻る。"""
        self.combined_on = False
        self._sync_combined_action()
        self._leave_combined()
        if message:
            self.statusBar().showMessage(message.replace("\n", " "), 10000)
            box = QMessageBox(QMessageBox.Icon.Information, "全部つなげて表示", message, parent=self)
            box.setModal(False)
            box.show()

    def _check_combined_limit(self) -> bool:
        """メモリの上限を下げて、つなげた表が上限を超えたらオフに戻す。戻したら True。"""
        state = self._combined_state
        if not self.combined_on or state is None or state.combined is None:
            return False
        if state.cell_count <= self.max_cached_cells:
            return False
        megabytes = state.cell_count * BYTES_PER_CELL // 1_000_000
        self._combine_failed(
            f"全部つなげた表は {megabytes:,} MB 以上あり、メモリの上限（{self.settings.cache_limit_mb:,} MB）を"
            "超えるため、ファイルごとのタブに戻しました。"
        )
        return True

    def _show_combined(self, table: CombinedTable) -> None:
        state = self._combined_state
        if state is None:
            folder = self.folder or Path()
            state = TabState(CsvFileEntry(0, folder / COMBINED_ENTRY_NAME))
            self._combined_state = state
        state.discard_data()
        state.combined = table
        state.result = LoadResult([], table.data.column_count, table.encoding, table.delimiter, table.warnings)
        self._current = None
        self.tab_bar.hide()
        self._show_state(state)

    def _build_combined_model(self, state: TabState) -> None:
        table = state.combined
        colors = {s.entry.path: s.manual_colors for s in self.states}
        state.manual_colors = SplitColors(
            table.parts, [colors.setdefault(part.entry.path, {}) for part in table.parts]
        )
        model = CsvTableModel(
            table.data,
            self._priority(),
            self,
            rules=self.color_rules,
            manual_colors=state.manual_colors,
            names=self.column_names,
        )
        model.set_file_parts([p.start for p in table.parts], [p.present for p in table.parts])
        model.set_priority(self._priority(), self.only_priority_on)
        model.set_view(state.filter_text, self._change_excluded(), self._highlight_excluded())
        state.model = model
        self._apply_pattern(model)

    def _go_to_part(self, index: int) -> bool:
        """つなげた表で、parts[index] のファイルの先頭の行（隠れていればその次に見える行）へ移る。"""
        state = self._current
        if state is None or state.combined is None or state.model is None:
            return False
        start = state.combined.parts[index].start
        model = state.model
        for view_row in range(model.rowCount()):
            if model.source_row(view_row) >= start:
                self.table.go_to_row(view_row)
                self._update_location()
                return True
        return False

    def _current_part(self) -> int:
        """つなげた表で、今のセル（なければいちばん上に見えている行）がどのファイルか。"""
        state = self._current
        model = state.model
        row = self.table.current_row()
        if row < 0:
            row = self.table.top_row()
        for view_row in range(row, model.rowCount()):  # 補助の行なら、その下のメインの行で決める
            source = model.source_row(view_row)
            if source >= 0:
                return state.combined.part_index(source)
        return len(state.combined.parts) - 1

    def _step_file(self, step: int) -> None:
        state = self._current
        if state is None or state.combined is None or state.model is None or not state.combined.parts:
            return
        count = len(state.combined.parts)
        self._go_to_part((self._current_part() + step) % count)

    def _jump_to_file(self, number: int) -> None:
        state = self._current
        if state is None or state.combined is None:
            return
        for i, part in enumerate(state.combined.parts):
            if part.entry.number == number:
                if self._go_to_part(i):
                    self.jump_edit.selectAll()
                else:
                    self.statusBar().showMessage(f"番号 {number} のファイルの行は表示されていません", 4000)
                return
        self.statusBar().showMessage(f"番号 {number} のファイルはありません", 4000)

    # ---- 優先列・列セット ----

    def _priority(self) -> list[str]:
        return self.settings.priority()

    def set_priority(self, names: list[str]) -> None:
        self.settings.set_priority(names)
        if not names:
            self.only_priority_on = False  # 優先列がなければ「列セットの列だけ」はオフ
        self._apply_columns()
        self._refresh_set_combo()

    def _apply_columns(self) -> None:
        """優先列と「列セットの列だけ」を、読み込んであるすべてのタブに反映する。"""
        names = self._priority()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for model in self._models():
                model.set_priority(names, self.only_priority_on)
        finally:
            QApplication.restoreOverrideCursor()
        self._sync_only_priority_action()
        self._update_status()

    def _sync_only_priority_action(self) -> None:
        self.only_priority_action.blockSignals(True)
        self.only_priority_action.setChecked(self.only_priority_on)
        self.only_priority_action.blockSignals(False)
        self.only_priority_action.setEnabled(bool(self._priority()))

    def set_only_priority(self, on: bool) -> None:
        """固定列と優先列だけを表示する。優先列がないときはオンにしない。"""
        on = bool(on) and bool(self._priority())
        if on == self.only_priority_on:
            self._sync_only_priority_action()
            return
        self.only_priority_on = on
        self._apply_columns()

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
        self._sync_only_priority_action()
        self._refresh_set_menu(sets, priority)

    def _refresh_set_menu(self, sets: list[ColumnSet], priority: list[str]) -> None:
        """「列」→「列セット」の中身。今の並びと同じセットにチェックを付ける。"""
        self.set_menu.clear()
        none = self.set_menu.addAction("優先列なし\tCtrl+0", self.clear_priority)
        none.setCheckable(True)
        none.setChecked(not priority)
        if sets:
            self.set_menu.addSeparator()
        match = matching_set(sets, priority) if priority else None
        for i, column_set in enumerate(sets):
            key = f"\tCtrl+{i + 1}" if i < MAX_SHORTCUT_SETS else ""
            action = self.set_menu.addAction(
                column_set.name.replace("&", "&&") + key, lambda i=i: self.apply_column_set(i)
            )
            action.setCheckable(True)
            action.setChecked(i == match)
            action.setToolTip(describe_columns(column_set.columns))
        self.set_menu.setToolTipsVisible(True)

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
        dialog = ColumnSetsDialog(
            self.settings.column_sets(),
            self._priority(),
            self,
            file_folder=self.settings.sets_file_folder or self.settings.last_folder,
        )
        accepted = dialog.exec()
        if dialog.file_folder:
            self.settings.sets_file_folder = dialog.file_folder
        if accepted:
            self.settings.set_column_sets(dialog.sets())
            self._refresh_set_combo()

    def edit_column_order(self) -> None:
        state = self._current
        if state is None or state.model is None:
            return
        columns = state.model.table.columns
        dialog = PriorityDialog(
            columns[FIXED_COLUMN_COUNT:],
            columns[:FIXED_COLUMN_COUNT],
            self._priority(),
            self,
            names=self.column_names,
        )
        if dialog.exec():
            self.set_priority(dialog.priority())

    def _on_header_menu(self, view_column: int, global_pos: QPoint) -> None:
        state = self._current
        if state is None or state.model is None:
            return
        source = state.model.source_column(view_column)
        name = state.model.column_name(view_column)
        label = self.column_label(name)
        priority = self._priority()

        menu = QMenu(self)
        if source < 0:
            menu.addAction(f"「{label}」は補助 CSV の列です").setEnabled(False)
        elif source < FIXED_COLUMN_COUNT:
            menu.addAction(f"「{label}」は固定列です").setEnabled(False)
        elif name in priority:
            menu.addAction(
                f"「{label}」の優先表示を解除",
                lambda: self.set_priority([n for n in priority if n != name]),
            )
        else:
            menu.addAction(f"「{label}」を左へ優先表示", lambda: self.set_priority(priority + [name]))
        if priority:
            menu.addAction("優先列をすべて解除", lambda: self.set_priority([]))
        menu.addSeparator()
        menu.addAction("列の並び…", self.edit_column_order)
        menu.exec(global_pos)

    # ---- 行の色 ----

    def _add_row_color_actions(self, menu: QMenu, view_rows: list[int]) -> None:
        state = self._current
        model = state.model if state else None
        if model is not None:
            view_rows = [r for r in view_rows if not model.is_aux_row(r)]
        if not view_rows:
            menu.addAction("補助 CSV の行には色をつけられません").setEnabled(False)
            return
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
            if source < 0:
                continue  # 補助の行には色をつけない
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
        dialog = ColorRulesDialog(self.color_rules, columns, self, names=self.column_names)
        if dialog.exec():
            self.set_color_rules(dialog.rules())

    def set_color_rules(self, rules: list[ColorRule]) -> None:
        self.color_rules = rules
        self.settings.set_color_rules(rules)
        for model in self._models():
            model.set_rules(rules)

    # ---- ステータス ----

    def _update_status(self) -> None:
        state = self._current
        if state is None or state.model is None or state.result is None:
            self.status_label.setText("")
            return
        model, result = state.model, state.result
        total = model.table.row_count
        if model.change_excluded is not None:
            rows = f"変化あり {model.visible_row_count:,} / {total:,} 行"
        else:
            rows = f"{total:,} 行"
        if model.highlight_excluded is not None:
            rows += "（変化したセルを強調）"
        if model.only_priority or state.filter_text:
            columns = f"表示 {model.columnCount():,} / {model.table.column_count:,} 列" + (
                "（列名フィルタ中）" if state.filter_text else ""
            )
        else:
            columns = f"{model.table.column_count:,} 列"
        parts = [
            f"全部 {len(state.combined.parts)} ファイル" if state.combined else state.entry.path.name,
            rows,
            columns,
            result.encoding,
            "区切り: " + DELIMITER_NAMES.get(result.delimiter, result.delimiter),
        ]
        aux_status = self._aux_status(model)
        if aux_status:
            parts.insert(2, aux_status)
        pattern_status = self._pattern_status(model)
        if pattern_status:
            parts.insert(2, pattern_status)
        self.status_label.setText("   |   ".join(parts))
        self._update_location()

    def _update_location(self) -> None:
        """全部つなげた表で、今のセルの行がどのファイルの何行目かをステータスバーの右に出す。"""
        state = self._current
        text = ""
        if state is not None and state.combined is not None and state.model is not None:
            model = state.model
            row = self.table.current_row()
            if 0 <= row < model.rowCount():
                source = model.source_row(row)
                if source < 0:
                    text = "補助 CSV の行"
                else:
                    part = state.combined.parts[state.combined.part_index(source)]
                    text = f"{part.entry.path.name} の {source - part.start + 1:,} 行目"
        self.location_label.setText(text)
        self.location_label.setVisible(bool(text))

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

    @staticmethod
    def _dropped_pattern(event) -> Path | None:
        """ドロップされた試験パターン（xlsm）。なければ None。"""
        mime = event.mimeData()
        if not mime.hasUrls():
            return None
        for url in mime.urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.is_file() and path.suffix.lower() == PATTERN_SUFFIX:
                    return path
        return None

    def dragEnterEvent(self, event):
        if self._dropped_pattern(event) is not None or self._dropped_folder(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        pattern = self._dropped_pattern(event)
        if pattern is not None:  # xlsm は試験パターンとして取り込む（入っているフォルダは開かない）
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.import_test_pattern(pattern))
            return
        folder = self._dropped_folder(event)
        if folder is not None:
            event.acceptProposedAction()
            self.open_folder(folder)

    def closeEvent(self, event):
        self._cancel_combine()
        rect = self.normalGeometry() if self.isMaximized() else self.geometry()
        if rect.width() > 0 and rect.height() > 0:
            self.settings.window = WindowGeometry(
                rect.x(), rect.y(), rect.width(), rect.height(), self.isMaximized()
            )
        super().closeEvent(event)

    # ---- 設定ファイル ----

    def _restore_window(self, geometry: WindowGeometry | None) -> None:
        """保存した位置と大きさに戻す。どの画面にも入らない位置なら初期の大きさ。"""
        if geometry is not None:
            rect = QRect(geometry.x, geometry.y, geometry.width, geometry.height)
            if any(s.availableGeometry().intersects(rect) for s in QGuiApplication.screens()):
                self.setGeometry(rect)
                if geometry.maximized:
                    self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
                return
        self.resize(1200, 760)

    def _ask_settings_conflict(self) -> bool:
        """設定ファイルが外で変わっていたら聞く。読み直すなら True。"""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("設定ファイル")
        box.setText(
            f"設定ファイル {self.settings.path.name} が、アプリの外で変更されています。\n"
            "どちらを使いますか？"
        )
        reload_button = box.addButton("読み直す（手で直した内容を使う）", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("上書きする（アプリの内容で保存する）", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(reload_button)
        box.exec()
        return box.clickedButton() is reload_button

    def _show_settings_problem(self) -> None:
        """設定の読み込みで困ったことを知らせる（待たせない）。"""
        if not self.settings.problem:
            return
        self.statusBar().showMessage(self.settings.problem, 15000)
        box = QMessageBox(QMessageBox.Icon.Warning, "設定ファイル", self.settings.problem, parent=self)
        box.setModal(False)
        box.show()

    def open_settings_file(self) -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.settings.path))):
            QMessageBox.information(self, "設定ファイル", f"設定ファイルの場所:\n{self.settings.path}")

    def reload_settings_file(self) -> None:
        """手で直した設定ファイルを読み直し、画面に反映する。"""
        self.settings.reload()
        self._apply_settings_from_file()
        if self.settings.problem:
            self._show_settings_problem()
        else:
            self.statusBar().showMessage("設定ファイルを読み直しました", 4000)

    def _apply_settings_from_file(self) -> None:
        """読み直した設定を画面に反映する。"""
        self.color_rules = self.settings.color_rules()
        self.column_names = ColumnNames(self.settings.column_names())
        self.max_cached_cells = self.settings.cache_limit_mb * 1_000_000 // BYTES_PER_CELL
        for model in self._models():
            model.set_rules(self.color_rules)
            model.set_names(self.column_names)
        self._apply_pattern_all()
        size = self.settings.font_size or self.default_font_size
        if size != self.font_size:
            self.set_font_size(size)
        if not self._priority():
            self.only_priority_on = False
        self._apply_columns()
        self._refresh_set_combo()
        self._refresh_exclude_combo()
        self._forget_aux()
        if not self.settings.aux_settings().file_name:
            self.aux_on = False
        self._update_aux_action()
        if self.settings.file_pattern != self._pattern_in_use:
            self.set_file_pattern(self.settings.file_pattern)
        else:
            self._apply_change_filter()
        if not self._check_combined_limit():
            self._evict_old_tabs()
