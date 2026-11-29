"""TableData を QTableView に表示するためのモデル。"""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from .table_data import FIXED_COLUMN_COUNT, TableData, compute_column_order

_TOOLTIP_MIN_LENGTH = 40

# data() は表示中のセルごとに何度も呼ばれるので、役割と配置の値は先に int にしておく。
_DISPLAY = int(Qt.ItemDataRole.DisplayRole.value)
_ALIGNMENT = int(Qt.ItemDataRole.TextAlignmentRole.value)
_TOOLTIP = int(Qt.ItemDataRole.ToolTipRole.value)
_ALIGN_RIGHT = int((Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter).value)
_ALIGN_LEFT = int((Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter).value)


class CsvTableModel(QAbstractTableModel):
    """表示上の行と列（ソート・フィルタ・列の並び替え後）を元のデータに対応づける。"""

    def __init__(self, data: TableData, priority: list[str], parent=None):
        super().__init__(parent)
        self.table = data
        self.priority = list(priority)
        self.sort_column: int | None = None  # 元の列番号
        self.sort_descending = False
        self.filter_text = ""
        self._column_order = compute_column_order(data.columns, self.priority)
        self._row_order = list(range(data.row_count))

    # ---- 表示上の位置と元の位置の変換 ----

    @property
    def fixed_column_count(self) -> int:
        return min(FIXED_COLUMN_COUNT, len(self._column_order))

    def source_column(self, view_column: int) -> int:
        return self._column_order[view_column]

    def view_column(self, source_column: int) -> int | None:
        try:
            return self._column_order.index(source_column)
        except ValueError:
            return None

    def source_row(self, view_row: int) -> int:
        return self._row_order[view_row]

    def cell_text(self, view_row: int, view_column: int) -> str:
        return self.table.rows[self._row_order[view_row]][self._column_order[view_column]]

    def column_name(self, view_column: int) -> str:
        return self.table.columns[self._column_order[view_column]]

    @property
    def visible_row_count(self) -> int:
        return len(self._row_order)

    # ---- 状態の変更 ----

    def set_view_state(self, sort_column: int | None, descending: bool, filter_text: str) -> None:
        self.beginResetModel()
        self.sort_column = sort_column
        self.sort_descending = descending
        self.filter_text = filter_text
        self._row_order = self.table.row_order(sort_column, descending, filter_text)
        self.endResetModel()

    def set_priority(self, priority: list[str]) -> None:
        order = compute_column_order(self.table.columns, priority)
        self.priority = list(priority)
        if order == self._column_order:
            return
        self.beginResetModel()
        self._column_order = order
        self.endResetModel()

    # ---- QAbstractTableModel ----

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._row_order)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._column_order)

    def data(self, index, role=_DISPLAY):
        role = getattr(role, "value", role)  # Qt からは int、Python から呼ぶと enum
        if role == _DISPLAY:
            return self.table.rows[self._row_order[index.row()]][self._column_order[index.column()]]
        if role == _ALIGNMENT:
            if self.table.is_numeric(self._column_order[index.column()]):
                return _ALIGN_RIGHT
            return _ALIGN_LEFT
        if role == _TOOLTIP:
            text = self.cell_text(index.row(), index.column())
            return text if len(text) >= _TOOLTIP_MIN_LENGTH or "\n" in text else None
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
                if 0 <= section < len(self._column_order):
                    return self.column_name(section)
        else:
            if role == Qt.ItemDataRole.DisplayRole and 0 <= section < len(self._row_order):
                return str(self._row_order[section] + 1)
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None
