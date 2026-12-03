"""TableData を QTableView に表示するためのモデル。

表示上の行・列は、元の番号のリスト（_row_order・_column_order）で元のデータに対応づける。
補助 CSV を差し込んでいるときは、補助の行・列を負の番号（補助の j 番目は ~j）で表す。
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor

from .aux_csv import AuxSettings, AuxTable, merge_order
from .coloring import ColorRule, evaluate_rules, text_color_for
from .column_names import ColumnNames
from .table_data import (
    FIXED_COLUMN_COUNT,
    TableData,
    compute_column_order,
    find_column,
    find_columns,
    show_column_name,
)

_TOOLTIP_MIN_LENGTH = 40

# data() は表示中のセルごとに何度も呼ばれるので、役割と配置の値は先に int にしておく。
_DISPLAY = int(Qt.ItemDataRole.DisplayRole.value)
_ALIGNMENT = int(Qt.ItemDataRole.TextAlignmentRole.value)
_TOOLTIP = int(Qt.ItemDataRole.ToolTipRole.value)
_BACKGROUND = int(Qt.ItemDataRole.BackgroundRole.value)
_FOREGROUND = int(Qt.ItemDataRole.ForegroundRole.value)
_ALIGN_RIGHT = int((Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter).value)
_ALIGN_LEFT = int((Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter).value)
# 変化フィルタがオンのとき、上の行から値が変わったセルなら True を返す役割（描画で使う）。
CHANGED_ROLE = int(Qt.ItemDataRole.UserRole.value) + 1

# 補助 CSV の差し込みで使う色（ライト, ダーク）。
ABSENT_COLORS = ("#d9d9d9", "#3c3c3c")  # その行にもともとない列のセル
AUX_ROW_COLORS = ("#fff6d5", "#4a4226")  # 補助の行


@dataclass
class AuxView:
    """このタブに差し込む補助 CSV。problem があれば差し込まない（理由）。"""

    table: AuxTable
    settings: AuxSettings
    main_key: int = 0  # メインのキー列（元の列番号）
    aux_key: int = 0  # 補助のキー列
    shown: tuple[int, ...] = ()  # 表示する補助の列（補助の列番号）
    order: tuple[int, ...] = ()  # 差し込んだ行の並び（メインは 0 以上、補助は ~j）
    problem: str = ""


def _resolve_key(columns: list[str], own: str, other: str) -> int | None:
    """own（このファイルのキー列名）で探す。空欄なら相手のキー列名と同じ列、それもなければ 1 列目。"""
    if own:
        return find_column(columns, own)
    if other:
        found = find_column(columns, other)
        if found is not None:
            return found
    return 0


def main_key_column(data: TableData, settings: AuxSettings) -> int | None:
    """メインのキー列の番号（build_aux_view と同じ決め方）。列がない・見つからなければ None。"""
    if not data.column_count:
        return None
    return _resolve_key(data.columns, settings.main_key, settings.aux_key)


def build_aux_view(
    data: TableData,
    aux: AuxTable,
    settings: AuxSettings,
    after: str | None = None,
    to_end: bool = False,
) -> AuxView:
    """after は前のタブのいちばん大きいキー（最初のタブなら None）、to_end は最後のタブなら True。"""
    view = AuxView(aux, settings)
    if not data.column_count:
        view.problem = "列がありません"
        return view
    if not aux.columns:
        view.problem = "補助 CSV に列がありません"
        return view
    main_key = _resolve_key(data.columns, settings.main_key, settings.aux_key)
    if main_key is None:
        view.problem = f"キー列 {show_column_name(settings.main_key)} がありません"
        return view
    aux_key = _resolve_key(aux.columns, settings.aux_key, settings.main_key)
    if aux_key is None:
        view.problem = f"補助 CSV にキー列 {show_column_name(settings.aux_key)} がありません"
        return view
    hidden = find_columns(aux.columns, settings.hidden_columns)
    view.main_key, view.aux_key = main_key, aux_key
    view.shown = tuple(
        j for j in range(len(aux.columns)) if j != aux_key and j not in hidden
    )
    view.order = tuple(
        merge_order(
            [row[main_key] for row in data.rows],
            [row[aux_key] for row in aux.rows],
            after,
            to_end,
        )
    )
    return view


class CsvTableModel(QAbstractTableModel):
    """表示上の行と列（フィルタ・列の並び替え・補助 CSV の差し込み後）を元のデータに対応づける。"""

    def __init__(
        self,
        data: TableData,
        priority: list[str],
        parent=None,
        rules: list[ColorRule] | None = None,
        manual_colors: dict[int, str] | None = None,
        names: ColumnNames | None = None,
    ):
        super().__init__(parent)
        self.table = data
        self.priority = list(priority)
        self.only_priority = False  # 固定列と優先列だけを表示する
        self.filter_text = ""  # 列名フィルタ。列名・日本語名にこの文字を含む列（と固定列）だけを表示する
        # 変化フィルタ。None ならオフ。オンなら除外する列名の集まり。
        self.change_excluded: frozenset[str] | None = None
        # 変化したセルの強調。None ならオフ。オンなら除外する列名の集まり（行は減らさない）。
        self.highlight_excluded: frozenset[str] | None = None
        self._change_columns: set[int] = set()  # 比べている元の列番号（目立たせる列）
        # 補助 CSV の差し込み。None ならオフ（problem があるときも差し込まない）。
        self.aux: AuxView | None = None
        self._absent_color = ABSENT_COLORS[0]
        self._aux_row_color = AUX_ROW_COLORS[0]
        self._column_order = compute_column_order(data.columns, self.priority)
        self._row_order = list(range(data.row_count))
        # 元の行番号 → 色。手でつけた色（タブの状態と共有）が、ルールの色より優先。
        self.manual_colors: dict[int, str] = manual_colors if manual_colors is not None else {}
        self._rule_colors = evaluate_rules(data, rules or [])
        self._brushes: dict[str, tuple[QBrush, QBrush]] = {}
        self.names = names or ColumnNames()
        # 全ファイルをつなげた表のとき、ファイルごとの先頭の行と、そのファイルにある列（全部なら None）。
        self._part_starts: list[int] = []
        # 試験パターンの時刻の行（元の行番号）とその色。手でつけた色より弱く、ルールの色より強い。
        self.pattern_rows: frozenset[int] = frozenset()
        self.pattern_color: str | None = None
        self._part_present: list[frozenset[int] | None] = []

    def set_file_parts(self, starts: list[int], present: list[frozenset[int] | None]) -> None:
        """つなげた表で、ファイルにない列のセルを灰色にするための情報を渡す。"""
        if any(p is not None for p in present):
            self._part_starts = list(starts)
            self._part_present = list(present)
        else:
            self._part_starts, self._part_present = [], []
        self.refresh_theme()

    def _missing_in_file(self, row: int, column: int) -> bool:
        """つなげた表で、元の行 row のファイルに列 column がなければ True。"""
        present = self._part_present[bisect_right(self._part_starts, row) - 1]
        return present is not None and column not in present

    # ---- 日本語名・見出し ----

    def japanese_name(self, view_column: int) -> str:
        return self.names.lookup(self.column_name(view_column))

    def header_text(self, view_column: int) -> str:
        """列見出しの文字。日本語名の一覧があれば 2 段（上：日本語名、下：列名）。"""
        name = self.column_name(view_column)
        shown = show_column_name(name)  # 前後に空白のある列名は引用符で囲む
        if self._column_order[view_column] < 0 and self.aux is not None:
            shown = self.aux.settings.header_prefix + shown
        if not self.names:
            return shown
        return f"{self.names.lookup(name)}\n{shown}"

    def set_names(self, names: ColumnNames) -> None:
        self.names = names
        if self.filter_text:  # 日本語名でも絞り込むので、列を選び直す
            self.beginResetModel()
            self._column_order = self._compute_columns(self.priority, self.only_priority)
            self._select_rows()
            self.endResetModel()
            return
        if self.columnCount():
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, self.columnCount() - 1)

    # ---- 行の色 ----

    def row_color(self, view_row: int) -> str | None:
        """手でつけた色 ＞ 試験パターンの色 ＞ ルールの色。補助の行には色をつけない。"""
        source = self._row_order[view_row]
        if source < 0:
            return None
        manual = self.manual_colors.get(source)
        if manual:
            return manual
        if source in self.pattern_rows:
            return self.pattern_color
        return self._rule_colors[source]

    def set_pattern(self, rows: frozenset[int], color: str | None) -> None:
        """試験パターンの時刻の行を塗る（rows が空なら外す）。"""
        self.pattern_rows = rows
        self.pattern_color = color if rows else None
        self.refresh_colors()

    def _brush_pair(self, color: str) -> tuple[QBrush, QBrush]:
        pair = self._brushes.get(color)
        if pair is None:
            pair = (QBrush(QColor(color)), QBrush(QColor(text_color_for(color))))
            self._brushes[color] = pair
        return pair

    def refresh_theme(self) -> None:
        """ライト／ダークに合わせて、補助 CSV の差し込みで使う色を決め直す。"""
        from .highlight import is_dark  # highlight がこのモジュールを読むので、ここで読む

        dark = is_dark()
        self._absent_color = ABSENT_COLORS[1] if dark else ABSENT_COLORS[0]
        self._aux_row_color = AUX_ROW_COLORS[1] if dark else AUX_ROW_COLORS[0]
        self.refresh_colors()

    def set_rules(self, rules: list[ColorRule]) -> None:
        self._rule_colors = evaluate_rules(self.table, rules)
        self.refresh_colors()

    def refresh_colors(self) -> None:
        """色が変わったことを表に知らせる（列幅などはリセットしない）。"""
        if self.rowCount() and self.columnCount():
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(self.rowCount() - 1, self.columnCount() - 1),
                [Qt.ItemDataRole.BackgroundRole, Qt.ItemDataRole.ForegroundRole],
            )

    # ---- 表示上の位置と元の位置の変換 ----

    @property
    def fixed_column_count(self) -> int:
        return min(FIXED_COLUMN_COUNT, len(self._column_order))

    def source_column(self, view_column: int) -> int:
        """元の列番号。補助の列なら負の数（~補助の列番号）。"""
        return self._column_order[view_column]

    def view_column(self, source_column: int) -> int | None:
        try:
            return self._column_order.index(source_column)
        except ValueError:
            return None

    def source_row(self, view_row: int) -> int:
        """元の行番号。補助の行なら負の数（~補助の行番号）。"""
        return self._row_order[view_row]

    def is_aux_row(self, view_row: int) -> bool:
        return self._row_order[view_row] < 0

    def is_absent(self, view_row: int, view_column: int) -> bool:
        """その行にもともとない列のセル（補助の行のメインの列、メインの行の補助の列）なら True。"""
        row = self._row_order[view_row]
        column = self._column_order[view_column]
        if row >= 0:
            if column < 0:
                return True
            return bool(self._part_starts) and self._missing_in_file(row, column)
        return column >= 0 and (self.aux is None or column != self.aux.main_key)

    def cell_text(self, view_row: int, view_column: int) -> str:
        row = self._row_order[view_row]
        column = self._column_order[view_column]
        if row >= 0:
            return self.table.rows[row][column] if column >= 0 else ""
        aux = self.aux
        if aux is None:
            return ""
        if column < 0:
            return aux.table.rows[~row][~column]
        return aux.table.rows[~row][aux.aux_key] if column == aux.main_key else ""

    def column_name(self, view_column: int) -> str:
        column = self._column_order[view_column]
        if column < 0:
            return self.aux.table.columns[~column] if self.aux is not None else ""
        return self.table.columns[column]

    def is_aux_column(self, view_column: int) -> bool:
        return self._column_order[view_column] < 0

    @property
    def visible_row_count(self) -> int:
        """表示しているメインの行の数（差し込んだ補助の行は数えない）。"""
        if self.aux_row_count == 0:
            return len(self._row_order)
        return sum(1 for row in self._row_order if row >= 0)

    @property
    def aux_row_count(self) -> int:
        """表示している補助の行の数。"""
        if self.aux is None or self.aux.problem:
            return 0
        return sum(1 for row in self._row_order if row < 0)

    def is_changed_cell(self, view_row: int, view_column: int) -> bool:
        """変化フィルタか強調がオンで、このセルが比べる列にあり、上の行から値が変わっていれば True。"""
        column = self._column_order[view_column]
        if column not in self._change_columns:
            return False
        row = self._row_order[view_row]
        return row >= 0 and row in self.table.column_change(column)

    # ---- 状態の変更 ----

    def set_filter_text(self, filter_text: str) -> None:
        self.set_view(filter_text, self.change_excluded, self.highlight_excluded)

    def set_view(
        self,
        filter_text: str,
        change_excluded: frozenset[str] | None,
        highlight_excluded: frozenset[str] | None = None,
    ) -> None:
        """列名フィルタ・変化フィルタ・変化したセルの強調を決めて列と行を選び直す。

        change_excluded と highlight_excluded は None でオフ、オンなら除外する列名。
        """
        self.beginResetModel()
        self.filter_text = filter_text
        self.change_excluded = change_excluded
        self.highlight_excluded = highlight_excluded
        self._column_order = self._compute_columns(self.priority, self.only_priority)
        self._select_rows()
        self.endResetModel()

    def set_aux(self, aux: AuxView | None) -> None:
        """補助 CSV の差し込みを変える（None でオフ）。"""
        if aux is not None:
            self.refresh_theme()
        self.beginResetModel()
        self.aux = aux
        self._column_order = self._compute_columns(self.priority, self.only_priority)
        self._select_rows()
        self.endResetModel()

    def _active_aux(self) -> AuxView | None:
        return self.aux if self.aux is not None and not self.aux.problem else None

    def _compute_columns(self, priority: list[str], only_priority: bool) -> list[int]:
        order = compute_column_order(self.table.columns, priority, only_priority)
        aux = self._active_aux()
        fixed = min(FIXED_COLUMN_COUNT, len(order))
        if aux is not None:
            order = order[:fixed] + [~j for j in aux.shown] + order[fixed:]
        if self.filter_text:  # 固定列は残し、ほかは列名・日本語名に当てはまる列だけ
            needle = self.filter_text.casefold()
            order = order[:fixed] + [c for c in order[fixed:] if self._name_matches(c, needle)]
        return order

    def _name_matches(self, column: int, needle: str) -> bool:
        """列名か日本語名に needle（casefold 済み）を含む列なら True。補助の列は負の番号。"""
        if column < 0:
            name = self.aux.table.columns[~column] if self.aux is not None else ""
        else:
            name = self.table.columns[column]
        return needle in name.casefold() or needle in self.names.lookup(name).casefold()

    @property
    def compares_changes(self) -> bool:
        """変化フィルタか変化したセルの強調がオン（上の行と比べている）なら True。"""
        return self.change_excluded is not None or self.highlight_excluded is not None

    def _select_rows(self) -> None:
        excluded = self.change_excluded if self.change_excluded is not None else self.highlight_excluded
        if excluded is None:
            columns = None
            self._change_columns = set()
        else:
            columns = self.table.compared_columns(excluded)
            if self.only_priority or self.filter_text:  # 表示している列だけを比べる
                shown = set(self._column_order)
                columns = [c for c in columns if c in shown]
            self._change_columns = set(columns)
        # 行を減らすのは変化フィルタだけ。強調だけなら全部の行を残す。
        main_rows = self.table.row_order(columns if self.change_excluded is not None else None)
        aux = self._active_aux()
        if aux is None:
            self._row_order = main_rows
            return
        # 補助の行は変化フィルタに関係なくいつも残す。
        keep_main = set(main_rows)
        self._row_order = [row for row in aux.order if row < 0 or row in keep_main]

    def set_priority(self, priority: list[str], only_priority: bool | None = None) -> None:
        """優先列と「優先列だけ表示」を変える（only_priority が None なら今のまま）。"""
        if only_priority is None:
            only_priority = self.only_priority
        order = self._compute_columns(priority, only_priority)
        self.priority = list(priority)
        if order == self._column_order and only_priority == self.only_priority:
            return
        self.beginResetModel()
        self._column_order = order
        self.only_priority = only_priority
        if self.compares_changes:
            self._select_rows()  # 表示している列だけを比べるときは、比べる列も変わる
        self.endResetModel()

    # ---- QAbstractTableModel ----

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._row_order)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._column_order)

    def data(self, index, role=_DISPLAY):
        role = getattr(role, "value", role)  # Qt からは int、Python から呼ぶと enum
        if role == _DISPLAY:
            row = self._row_order[index.row()]
            column = self._column_order[index.column()]
            if row >= 0 and column >= 0:
                return self.table.rows[row][column]
            return self.cell_text(index.row(), index.column())
        if role == _ALIGNMENT:
            column = self._column_order[index.column()]
            if column >= 0 and self.table.is_numeric(column):
                return _ALIGN_RIGHT
            return _ALIGN_LEFT
        if role == _BACKGROUND or role == _FOREGROUND:
            if (self.aux is not None and not self.aux.problem) or self._part_starts:
                if self.is_absent(index.row(), index.column()):
                    color = self._absent_color
                elif self.is_aux_row(index.row()):
                    color = self._aux_row_color
                else:
                    color = self.row_color(index.row())
            else:
                color = self.row_color(index.row())
            if color is None:
                return None
            background, text = self._brush_pair(color)
            return background if role == _BACKGROUND else text
        if role == CHANGED_ROLE:
            return self.is_changed_cell(index.row(), index.column())
        if role == _TOOLTIP:
            text = self.cell_text(index.row(), index.column())
            return text if len(text) >= _TOOLTIP_MIN_LENGTH or "\n" in text else None
        return None

    def row_label(self, view_row: int) -> str:
        """行番号の欄の文字。メインはファイルでの行番号、補助は頭の文字＋補助の通し番号。"""
        row = self._row_order[view_row]
        if row >= 0:
            return str(row + 1)
        prefix = self.aux.settings.row_prefix if self.aux is not None else ""
        return f"{prefix}{~row + 1}"

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if 0 <= section < len(self._column_order):
                if role == Qt.ItemDataRole.DisplayRole:
                    return self.header_text(section)
                if role == Qt.ItemDataRole.ToolTipRole:
                    name = self.column_name(section)
                    japanese = self.japanese_name(section)
                    label = f"{japanese}（{name}）" if japanese else name
                    return f"補助 CSV の列: {label}" if self.is_aux_column(section) else label
        else:
            if 0 <= section < len(self._row_order):
                if role == Qt.ItemDataRole.DisplayRole:
                    return self.row_label(section)
                if role == Qt.ItemDataRole.ToolTipRole and self.aux is not None:
                    row = self._row_order[section]
                    if row < 0:
                        file_name, number = self.aux.table.origins[~row]
                        return f"補助 CSV: {file_name} の {number} 件目（見出しの行を除く）"
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None
