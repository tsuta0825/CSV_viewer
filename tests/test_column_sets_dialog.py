import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QInputDialog

from csv_viewer.column_sets import ColumnSet
from csv_viewer.column_sets_dialog import ColumnSetsDialog


SETS = [ColumnSet("A", ["x"]), ColumnSet("B", ["y"]), ColumnSet("C", ["z"])]


def names(dialog):
    return [s.name for s in dialog.sets()]


def test_move_delete_overwrite(app):
    dialog = ColumnSetsDialog(SETS, ["new", "order"])
    assert "Ctrl+1" in dialog.list.item(0).text()

    dialog.list.setCurrentRow(2)
    dialog._move(-1)
    assert names(dialog) == ["A", "C", "B"]

    dialog.list.setCurrentRow(0)
    dialog._overwrite()
    assert dialog.sets()[0].columns == ["new", "order"]

    dialog._delete()
    assert names(dialog) == ["C", "B"]
    assert SETS[0].columns == ["x"]  # 元のリストは変えない


def test_rename_rejects_duplicate(app, monkeypatch):
    dialog = ColumnSetsDialog(SETS, [])
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("B", True)))
    dialog.list.setCurrentRow(0)
    dialog._rename()
    assert names(dialog) == ["A", "B", "C"]

    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: (" 請求 ", True)))
    dialog._rename()
    assert names(dialog) == ["請求", "B", "C"]
    assert not dialog.overwrite.isEnabled()  # 今の優先列が空なら上書きできない
