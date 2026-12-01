"""選択中のセル・行番号と列見出し・タブを目立たせる描画。

色は決まった青系で、ライト／ダークの画面でそれぞれ見やすい濃さにする。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QModelIndex, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPalette, QPen
from PySide6.QtWidgets import QHeaderView, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from .table_model import CHANGED_ROLE

CURRENT_BORDER_WIDTH = 2
CHANGED_BORDER_WIDTH = 1
HEADER_BAR_WIDTH = 3


@dataclass(frozen=True)
class HighlightColors:
    selection: QColor  # 選択範囲の塗り
    selection_text: QColor
    current_border: QColor  # 今のセルの枠
    header_fill: QColor  # 選択がある行番号・列見出しの塗り（半透明）
    header_bar: QColor  # 同じく、見出しの端の線
    tab: QColor  # 選んでいるタブの背景
    tab_text: QColor
    changed_border: QColor  # 変化フィルタで、上の行から変わったセルの枠


LIGHT = HighlightColors(
    selection=QColor("#1f63c6"),
    selection_text=QColor("#ffffff"),
    current_border=QColor("#ff8f00"),
    header_fill=QColor(31, 99, 198, 70),
    header_bar=QColor("#1f63c6"),
    tab=QColor("#1f63c6"),
    tab_text=QColor("#ffffff"),
    changed_border=QColor("#d32f2f"),
)

DARK = HighlightColors(
    selection=QColor("#2f74e0"),
    selection_text=QColor("#ffffff"),
    current_border=QColor("#ffc107"),
    header_fill=QColor(64, 140, 255, 90),
    header_bar=QColor("#5c9bff"),
    tab=QColor("#2f74e0"),
    tab_text=QColor("#ffffff"),
    changed_border=QColor("#ff6b6b"),
)


def is_dark() -> bool:
    app = QGuiApplication.instance()
    if app is None:
        return False
    if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark:
        return True
    return QGuiApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128


def colors() -> HighlightColors:
    return DARK if is_dark() else LIGHT


def tab_bar_style_sheet() -> str:
    c = colors()
    return (
        "QTabBar::tab { padding: 4px 12px; margin-right: 1px;"
        " border: 1px solid palette(mid); border-bottom: none;"
        " border-top-left-radius: 4px; border-top-right-radius: 4px;"
        " background: palette(button); color: palette(button-text); }"
        "QTabBar::tab:hover:!selected { background: palette(midlight); }"
        f"QTabBar::tab:selected {{ background: {c.tab.name()}; color: {c.tab_text.name()};"
        f" border-color: {c.tab.name()}; font-weight: bold; }}"
    )


class HighlightDelegate(QStyledItemDelegate):
    """選択範囲を濃い色で塗り、今のセルに太い枠を描く。

    変化フィルタで上の行から変わったセルは、太字・下線にして細い枠で囲む
    （背景色は行の色に使うので変えない）。
    """

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        c = colors()
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        # 標準の選択表示（スタイルによっては淡い）と点線の枠は使わず、自分で描く。
        opt.state &= ~QStyle.StateFlag.State_Selected
        opt.state &= ~QStyle.StateFlag.State_HasFocus
        changed = bool(index.data(CHANGED_ROLE))
        if changed:
            opt.font.setBold(True)
            opt.font.setUnderline(True)
        if selected:
            opt.backgroundBrush = c.selection
            opt.palette.setColor(QPalette.ColorRole.Text, c.selection_text)
        widget = opt.widget
        style = widget.style() if widget is not None else QGuiApplication.instance().style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)

        if changed:
            painter.save()
            painter.setPen(QPen(c.changed_border, CHANGED_BORDER_WIDTH))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(option.rect.adjusted(0, 0, -1, -1))
            painter.restore()

        view = self.parent()
        current = view.currentIndex() if view is not None else QModelIndex()
        if current.isValid() and current.row() == index.row() and current.column() == index.column():
            painter.save()
            pen = QPen(c.current_border, CURRENT_BORDER_WIDTH)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            half = CURRENT_BORDER_WIDTH // 2
            painter.drawRect(option.rect.adjusted(half, half, -half - 1, -half - 1))
            painter.restore()


class HighlightHeader(QHeaderView):
    """選択範囲がかかっている行番号・列見出しを色付けする。"""

    def __init__(self, orientation: Qt.Orientation, parent=None):
        super().__init__(orientation, parent)
        # 選択が変わったときに見出しを描き直させるため。描き方は paintSection で決める。
        self.setHighlightSections(True)

    def is_section_highlighted(self, logical_index: int) -> bool:
        selection = self.selectionModel()
        if selection is None:
            return False
        root = self.rootIndex()
        if self.orientation() == Qt.Orientation.Horizontal:
            return selection.columnIntersectsSelection(logical_index, root)
        return selection.rowIntersectsSelection(logical_index, root)

    def paintSection(self, painter: QPainter, rect: QRect, logical_index: int) -> None:
        painter.save()
        super().paintSection(painter, rect, logical_index)
        painter.restore()
        if not rect.isValid() or not self.is_section_highlighted(logical_index):
            return
        c = colors()
        painter.save()
        painter.fillRect(rect, c.header_fill)
        if self.orientation() == Qt.Orientation.Horizontal:
            bar = QRect(rect.left(), rect.bottom() - HEADER_BAR_WIDTH + 1, rect.width(), HEADER_BAR_WIDTH)
        else:
            bar = QRect(rect.right() - HEADER_BAR_WIDTH + 1, rect.top(), HEADER_BAR_WIDTH, rect.height())
        painter.fillRect(bar, c.header_bar)
        painter.restore()
