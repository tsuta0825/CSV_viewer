import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from csv_viewer.priority_dialog import PriorityDialog

COLUMNS = ["顧客名", "都市", "商品", "数量", "単価", "金額", "Status", "status_note"]


def visible_names(dialog):
    return [
        dialog.available.item(i).data(Qt.ItemDataRole.UserRole)
        for i in range(dialog.available.count())
        if not dialog.available.item(i).isHidden()
    ]


def test_search_filters_case_insensitively(app):
    dialog = PriorityDialog(COLUMNS, ["ID", "日付", "担当"], [])

    QTest.keyClicks(dialog.search, "STATUS")
    assert visible_names(dialog) == ["Status", "status_note"]
    assert dialog.match_label.text() == "2 / 8 列"

    dialog.search.setText("価")
    assert visible_names(dialog) == ["単価"]


def test_search_enter_adds_and_arrow_keys_pick_candidate(app):
    dialog = PriorityDialog(COLUMNS, [], [])

    # QTest.keyClicks は日本語の文字を送るとプロセスごと落ちるため、日本語は setText で入れる。
    dialog.search.setText("金")
    QTest.keyClick(dialog.search, Qt.Key.Key_Return)
    dialog.search.setText("status")
    QTest.keyClick(dialog.search, Qt.Key.Key_Down)  # 2 件目（status_note）へ
    QTest.keyClick(dialog.search, Qt.Key.Key_Return)

    assert dialog.priority() == ["金額", "status_note"]
    # 追加済みの列は選べない
    dialog.search.setText("金額")
    QTest.keyClick(dialog.search, Qt.Key.Key_Return)
    assert dialog.priority() == ["金額", "status_note"]


def test_enter_in_search_does_not_close_shown_dialog(app):
    dialog = PriorityDialog(COLUMNS, [], [])
    dialog.show()
    QTest.qWaitForWindowExposed(dialog)

    dialog.search.setText("数")
    QTest.keyClick(dialog.search, Qt.Key.Key_Return)
    QTest.keyClick(dialog.available, Qt.Key.Key_Return)

    assert dialog.isVisible()
    assert dialog.priority() == ["数量"]
    dialog.close()


def test_existing_priority_order_move_and_remove(app):
    dialog = PriorityDialog(COLUMNS, ["ID"], ["単価", "ない列", "ID", "都市"])

    assert dialog.priority() == ["単価", "ない列", "都市"]  # 固定列は外す、ない列は残す
    assert "このファイルにはない列" in dialog.chosen.item(1).text()

    dialog.chosen.setCurrentRow(2)
    dialog._move(-1)
    assert dialog.priority() == ["単価", "都市", "ない列"]

    dialog.chosen.setCurrentRow(0)
    QTest.keyClick(dialog.chosen, Qt.Key.Key_Delete)
    assert dialog.priority() == ["都市", "ない列"]
    assert "単価" in visible_names(dialog)
    dialog.search.setText("単価")
    QTest.keyClick(dialog.search, Qt.Key.Key_Return)  # 外した列はまた追加できる
    assert dialog.priority() == ["都市", "ない列", "単価"]

    dialog._clear()
    assert dialog.priority() == []
