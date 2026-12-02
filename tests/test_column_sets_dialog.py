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


def test_export_and_import_file(app, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    path = tmp_path / "sets.json"
    assert ColumnSetsDialog(SETS, []).export_to(path)

    dialog = ColumnSetsDialog([ColumnSet("A", ["old"]), ColumnSet("D", [])], [])
    monkeypatch.setattr(dialog, "_ask_conflict", lambda names: "overwrite")
    assert dialog.import_from(path)
    assert names(dialog) == ["A", "D", "B", "C"]
    assert dialog.sets()[0].columns == ["x"]
    assert dialog.file_folder == str(tmp_path)

    monkeypatch.setattr(dialog, "_ask_conflict", lambda names: "rename")
    dialog.import_from(path)
    assert names(dialog) == ["A", "D", "B", "C", "A (2)", "B (2)", "C (2)"]

    monkeypatch.setattr(dialog, "_ask_conflict", lambda names: None)  # やめる
    assert not dialog.import_from(path)
    assert len(dialog.sets()) == 7


def test_import_broken_file_warns(app, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a)))
    path = tmp_path / "broken.json"
    path.write_text("{", encoding="utf-8")
    dialog = ColumnSetsDialog(SETS, [])
    assert not dialog.import_from(path)
    assert not dialog.import_from(tmp_path / "missing.json")
    assert len(warnings) == 2
    assert names(dialog) == ["A", "B", "C"]
    assert ColumnSetsDialog([], []).export_button.isEnabled() is False


def test_import_into_empty_list(app, monkeypatch, tmp_path):
    """列セットが 0 件でも管理画面を開いてインポートできる。"""
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    path = tmp_path / "sets.json"
    assert ColumnSetsDialog(SETS, []).export_to(path)

    dialog = ColumnSetsDialog([], ["x"])
    assert dialog.list.count() == 1  # 案内の行
    assert "まだありません" in dialog.list.item(0).text()
    assert not dialog.list.item(0).flags()  # 選べない
    for button in (dialog.up, dialog.down, dialog.rename, dialog.overwrite, dialog.delete, dialog.export_button):
        assert not button.isEnabled()
    assert dialog.import_button.isEnabled()

    assert dialog.import_from(path)
    assert names(dialog) == ["A", "B", "C"]
    assert dialog.list.count() == 3  # 案内の行は消える
    assert dialog.rename.isEnabled()


def test_manage_action_enabled_without_sets(app, tmp_path):
    from PySide6.QtCore import QSettings

    from conftest import flush_deleted_objects
    from csv_viewer.main_window import MainWindow
    from csv_viewer.settings import AppSettings

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    try:
        assert not settings.column_sets()
        assert window.manage_sets_action.isEnabled()
    finally:
        window.close()
        window.deleteLater()
        flush_deleted_objects()
