"""最初の 3 列を左に固定して表示する表ウィジェット。

左右 2 つの QTableView に同じモデルと選択モデルを渡し、左には固定列だけ、
右には残りの列だけを表示する。縦スクロールは左右で同期させる。
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QFontMetrics, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QMenu,
    QTableView,
    QWidget,
)

from .highlight import HighlightDelegate, HighlightHeader
from .table_data import to_tsv
from .table_model import CsvTableModel

MAX_AUTO_COLUMN_WIDTH = 300
MIN_COLUMN_WIDTH = 40
WIDTH_SAMPLE_ROWS = 50  # 自動の列幅を決めるときに見る行数
CELL_EXTRA_WIDTH = 14  # セルの左右の余白
HEADER_EXTRA_WIDTH = 28  # 見出しの左右の余白
RESIZE_PRECISION_ROWS = 200
LEFT_MAX_WIDTH_RATIO = 0.5
ROW_EXTRA_HEIGHT = 8  # 行の高さ = 文字の高さ + これ


class _CopyTableView(QTableView):
    copyRequested = Signal()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copyRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class FrozenTableWidget(QWidget):
    headerContextMenuRequested = Signal(int, QPoint)  # 表示上の列番号, 画面座標
    zoomRequested = Signal(int)  # Ctrl+ホイール。+1 で大きく、-1 で小さく
    currentRowChanged = Signal(int)  # 今のセルの行（表示上の行番号。なければ -1）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model: CsvTableModel | None = None
        self._widths_before_reset: dict[int, int] | None = None
        # セルの右クリックメニューに項目を足す関数（メニュー, 対象の表示上の行番号）。
        self.extend_cell_menu: Callable[[QMenu, list[int]], None] | None = None
        self.left = _CopyTableView(self)
        self.right = _CopyTableView(self)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.left)
        layout.addWidget(self.right, 1)

        row_height = self.fontMetrics().height() + ROW_EXTRA_HEIGHT
        for view in (self.left, self.right):
            view.viewport().installEventFilter(self)
            view.setHorizontalHeader(HighlightHeader(Qt.Orientation.Horizontal, view))
            view.setVerticalHeader(HighlightHeader(Qt.Orientation.Vertical, view))
            view.setItemDelegate(HighlightDelegate(view))
            view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
            view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            view.setWordWrap(False)
            view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
            view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
            view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(
                lambda pos, v=view: self._show_cell_menu(v, pos)
            )
            view.copyRequested.connect(self.copy_selection)

            vheader = view.verticalHeader()
            vheader.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
            vheader.setDefaultSectionSize(row_height)
            vheader.setResizeContentsPrecision(RESIZE_PRECISION_ROWS)

            hheader = view.horizontalHeader()
            hheader.setSectionsClickable(True)
            hheader.setMinimumSectionSize(MIN_COLUMN_WIDTH)
            hheader.setResizeContentsPrecision(RESIZE_PRECISION_ROWS)
            hheader.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            hheader.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            hheader.customContextMenuRequested.connect(
                lambda pos, h=hheader: self._on_header_menu(h, pos)
            )
            hheader.sectionResized.connect(self._schedule_left_width_update)

        # 左（固定列）は縦スクロールバーを出さず、右のスクロールに合わせる。
        self.left.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.left.setFrameShape(QTableView.Shape.NoFrame)
        self.right.setFrameShape(QTableView.Shape.NoFrame)
        self.right.verticalHeader().hide()
        self.left.verticalScrollBar().valueChanged.connect(self.right.verticalScrollBar().setValue)
        self.right.verticalScrollBar().valueChanged.connect(self.left.verticalScrollBar().setValue)
        # 右のスクロール範囲が変わったら左にも合わせる（左にはスクロールバーがないため）。
        self.right.verticalScrollBar().rangeChanged.connect(
            lambda _min, _max: self.left.verticalScrollBar().setValue(
                self.right.verticalScrollBar().value()
            )
        )

        self._left_width_timer = QTimer(self)
        self._left_width_timer.setSingleShot(True)
        self._left_width_timer.timeout.connect(self._update_left_width)

    # ---- 文字サイズ ----

    def font_point_size(self) -> float:
        return self.left.font().pointSizeF()

    def set_font_point_size(self, size: float) -> None:
        """表（セル・行番号・列見出し）の文字サイズを変え、行の高さも合わせる。"""
        for view in (self.left, self.right):
            font = QFont(view.font())
            font.setPointSizeF(size)
            view.setFont(font)
            view.verticalHeader().setDefaultSectionSize(
                QFontMetrics(font).height() + ROW_EXTRA_HEIGHT
            )
        self._schedule_left_width_update()

    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.Type.Wheel
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            delta = event.angleDelta().y()
            if delta:
                self.zoomRequested.emit(1 if delta > 0 else -1)
            return True
        return super().eventFilter(watched, event)

    # ---- モデル ----

    def model(self) -> CsvTableModel | None:
        return self._model

    def set_model(self, model: CsvTableModel | None) -> None:
        if self._model is not None:
            try:
                self._model.modelAboutToBeReset.disconnect(self._on_model_about_to_reset)
                self._model.modelReset.disconnect(self._on_model_reset)
            except (RuntimeError, TypeError):
                pass
        old_selection = [self.left.selectionModel(), self.right.selectionModel()]

        self._model = model
        self.left.setModel(model)
        self.right.setModel(model)
        if model is not None:
            # 左右で選択を共有する。
            own = self.right.selectionModel()
            self.right.setSelectionModel(self.left.selectionModel())
            if own is not None:
                own.deleteLater()
            self.left.selectionModel().currentRowChanged.connect(
                lambda current, _previous: self.currentRowChanged.emit(current.row())
            )
            model.modelAboutToBeReset.connect(self._on_model_about_to_reset)
            model.modelReset.connect(self._on_model_reset)
        for selection in {id(s): s for s in old_selection if s is not None}.values():
            selection.deleteLater()
        self._apply_column_visibility()
        self._schedule_left_width_update()

    def _on_model_about_to_reset(self) -> None:
        # リセットでヘッダーの列幅が初期化されるので、元の列番号で覚えておく。
        self._widths_before_reset = self.column_widths()

    def _on_model_reset(self) -> None:
        self._apply_column_visibility()
        self.apply_column_widths(self._widths_before_reset)
        self._widths_before_reset = None

    def _apply_column_visibility(self) -> None:
        model = self._model
        if model is None:
            return
        fixed = model.fixed_column_count
        for column in range(model.columnCount()):
            self.left.setColumnHidden(column, column >= fixed)
            self.right.setColumnHidden(column, column < fixed)
        self.right.setVisible(model.columnCount() > fixed)

    # ---- 列幅 ----

    def _view_for_column(self, view_column: int) -> QTableView:
        model = self._model
        if model is not None and view_column < model.fixed_column_count:
            return self.left
        return self.right

    def column_widths(self) -> dict[int, int]:
        """元の列番号 → 列幅。"""
        model = self._model
        if model is None:
            return {}
        return {
            model.source_column(c): self._view_for_column(c).columnWidth(c)
            for c in range(model.columnCount())
        }

    def apply_column_widths(self, widths: dict[int, int] | None) -> None:
        """保存した列幅を適用する。保存がない列は内容に合わせる（最大 300px）。"""
        model = self._model
        if model is None:
            return
        widths = widths or {}
        for column in range(model.columnCount()):
            view = self._view_for_column(column)
            saved = widths.get(model.source_column(column))
            view.setColumnWidth(
                column, saved if saved is not None else self._estimate_width(view, column)
            )
        self._schedule_left_width_update()

    def _estimate_width(self, view: QTableView, column: int) -> int:
        """列見出しと先頭の数十行の文字幅から列幅を決める。

        QTableView.resizeColumnToContents は全セルにモデルを何度も問い合わせるため、
        列が数百あると数秒かかる。ここでは表示する文字列の幅だけを測る。
        """
        model = self._model
        cell_metrics = view.fontMetrics()
        header_metrics = view.horizontalHeader().fontMetrics()
        width = (
            max(header_metrics.horizontalAdvance(line) for line in model.header_text(column).split("\n"))
            + HEADER_EXTRA_WIDTH
        )
        for row in range(min(model.rowCount(), WIDTH_SAMPLE_ROWS)):
            text = model.cell_text(row, column)
            if text:
                line = text.split("\n", 1)[0]
                width = max(width, cell_metrics.horizontalAdvance(line) + CELL_EXTRA_WIDTH)
                if width >= MAX_AUTO_COLUMN_WIDTH:
                    return MAX_AUTO_COLUMN_WIDTH
        return max(MIN_COLUMN_WIDTH, width)

    def _schedule_left_width_update(self, *_args) -> None:
        self._left_width_timer.start(0)

    def _update_left_width(self) -> None:
        model = self._model
        width = self.left.verticalHeader().sizeHint().width()
        if model is not None:
            for column in range(model.fixed_column_count):
                width += self.left.columnWidth(column)
        width += 2 * self.left.frameWidth() + 2
        if self.right.isVisible():
            width = min(width, int(self.width() * LEFT_MAX_WIDTH_RATIO))
            self.left.setFixedWidth(max(width, 0))
        else:
            self.left.setMinimumWidth(0)
            self.left.setMaximumWidth(16777215)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_left_width_update()

    # ---- スクロール ----

    def scroll_position(self) -> tuple[int, int]:
        return self.right.verticalScrollBar().value(), self.right.horizontalScrollBar().value()

    def set_scroll_position(self, vertical: int, horizontal: int) -> None:
        self.right.verticalScrollBar().setValue(vertical)
        self.left.verticalScrollBar().setValue(vertical)
        self.right.horizontalScrollBar().setValue(horizontal)

    def current_row(self) -> int:
        """今のセルの行（表示上の行番号）。なければ -1。"""
        selection_model = self.left.selectionModel()
        if selection_model is None:
            return -1
        return selection_model.currentIndex().row()

    def top_row(self) -> int:
        """いちばん上に見えている行（表示上の行番号）。"""
        return max(0, self.right.rowAt(0))

    def go_to_row(self, view_row: int) -> None:
        """その行を一番上に出し、今のセルをその行に移す（列は今のまま）。"""
        model = self._model
        if model is None or not 0 <= view_row < model.rowCount():
            return
        selection_model = self.left.selectionModel()
        column = max(0, selection_model.currentIndex().column())
        index = model.index(view_row, column)
        selection_model.setCurrentIndex(
            index, selection_model.SelectionFlag.ClearAndSelect
        )
        top = self.left.verticalHeader().sectionPosition(view_row)
        self.right.verticalScrollBar().setValue(top)
        self.left.verticalScrollBar().setValue(top)

    # ---- コピー ----

    def selected_tsv(self) -> str:
        model = self._model
        selection_model = self.left.selectionModel()
        if model is None or selection_model is None:
            return ""
        ranges = [
            (r.top(), r.bottom(), r.left(), r.right()) for r in selection_model.selection()
        ]
        if not ranges:
            return ""
        rows = sorted({row for top, bottom, _l, _r in ranges for row in range(top, bottom + 1)})
        columns = sorted(
            {col for _t, _b, left, right in ranges for col in range(left, right + 1)}
        )

        def selected(row: int, col: int) -> bool:
            return any(t <= row <= b and l <= col <= r for t, b, l, r in ranges)

        single = len(ranges) == 1
        lines = []
        for row in rows:
            lines.append(
                [
                    model.cell_text(row, col) if single or selected(row, col) else ""
                    for col in columns
                ]
            )
        return to_tsv(lines)

    def copy_selection(self) -> None:
        text = self.selected_tsv()
        if text:
            QGuiApplication.clipboard().setText(text)

    def copy_cell(self, view_row: int, view_column: int) -> None:
        if self._model is not None:
            QGuiApplication.clipboard().setText(self._model.cell_text(view_row, view_column))

    def select_all(self) -> None:
        self.left.selectAll()

    # ---- メニュー ----

    def _show_cell_menu(self, view: QTableView, pos: QPoint) -> None:
        index = view.indexAt(pos)
        menu = QMenu(self)
        copy_cell = QAction("このセルをコピー", menu)
        copy_cell.setEnabled(index.isValid())
        copy_cell.triggered.connect(lambda: self.copy_cell(index.row(), index.column()))
        menu.addAction(copy_cell)
        copy_selection = QAction("選択範囲をコピー", menu)
        copy_selection.setShortcut(QKeySequence.StandardKey.Copy)
        has_selection = self.left.selectionModel() is not None and self.left.selectionModel().hasSelection()
        copy_selection.setEnabled(bool(has_selection))
        copy_selection.triggered.connect(self.copy_selection)
        menu.addAction(copy_selection)
        if self.extend_cell_menu is not None and index.isValid():
            menu.addSeparator()
            self.extend_cell_menu(menu, self.rows_for_menu(index.row()))
        menu.exec(view.viewport().mapToGlobal(pos))

    def selected_rows(self) -> list[int]:
        """選択範囲に含まれる行（表示上の行番号）。"""
        selection_model = self.left.selectionModel()
        if selection_model is None:
            return []
        rows = set()
        for selection_range in selection_model.selection():
            rows.update(range(selection_range.top(), selection_range.bottom() + 1))
        return sorted(rows)

    def rows_for_menu(self, clicked_row: int) -> list[int]:
        """右クリックした行が選択範囲内なら選択中の全行、そうでなければその行だけ。"""
        rows = self.selected_rows()
        return rows if clicked_row in rows else [clicked_row]

    def _on_header_menu(self, header: QHeaderView, pos: QPoint) -> None:
        column = header.logicalIndexAt(pos)
        if column >= 0:
            self.headerContextMenuRequested.emit(column, header.mapToGlobal(pos))
