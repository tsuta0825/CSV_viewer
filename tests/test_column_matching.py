"""列名の扱い：列名はそのまま使い、どの機能も完全一致で探す（大文字小文字・前後の空白が違えば別の列）。"""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings

from conftest import flush_deleted_objects
from csv_viewer.aux_csv import AuxSettings, load_aux
from csv_viewer.main_window import MainWindow
from csv_viewer.settings import AppSettings
from csv_viewer.coloring import ColorRule, Condition, compile_rules
from csv_viewer.column_names import ColumnNames
from csv_viewer.table_data import (
    TableData,
    clean_header,
    compute_column_order,
    duplicate_name_warning,
    find_column,
    show_column_name,
)
from csv_viewer.table_model import CsvTableModel, build_aux_view


def test_clean_header_keeps_names_as_they_are():
    assert clean_header([" date", "name　", "  ", "x"], 5) == [" date", "name　", "列3", "x", "列5"]
    data = TableData([[" date ", "id"], ["1", "2"]], 2)
    assert data.columns == [" date ", "id"]


def test_find_column_is_exact():
    columns = ["Date", "date", " date", "id"]
    assert find_column(columns, "date") == 1
    assert find_column(columns, "Date") == 0
    assert find_column(columns, " date") == 2
    assert find_column(columns, "DATE") is None
    assert find_column(columns, " id ") is None
    assert find_column(["a", "a"], "a") == 0  # 同じ名前なら左の列


def test_duplicate_name_warning_only_for_identical_names():
    assert duplicate_name_warning(["Date", "date", " date"]) is None  # 別の列
    warning = duplicate_name_warning(["date", "id", "date", " x", " x"])
    assert warning == '同じ名前の列があります（左の列を使います）: date、" x"'


def test_every_feature_uses_exact_names():
    data = TableData([["no", "time", "label", "Speed", "speed", "MODE"], ["1", "a", "b", "10", "11", "ON"]], 6)
    # 優先列
    assert compute_column_order(data.columns, ["speed"]) == [0, 1, 2, 4, 3, 5]
    assert compute_column_order(data.columns, ["mode"]) == [0, 1, 2, 3, 4, 5]
    # 変化フィルタの除外リスト
    assert data.compared_columns(["speed", "Mode"]) == [3, 5]
    # 色のルール
    rules = [ColorRule("r", "#ffcc00", [Condition("mode", "equals", "on")])]
    assert compile_rules(rules, data.columns) == []
    rules = [ColorRule("r", "#ffcc00", [Condition("MODE", "equals", "on")])]
    assert len(compile_rules(rules, data.columns)) == 1


def test_japanese_names_fall_back_to_case_but_not_spaces():
    names = ColumnNames([("speed", "速度"), ("Mode", "モード"), ("mode", "状態")])
    assert names.lookup("Speed") == "速度"  # 完全一致がなければ大文字小文字を無視
    assert names.lookup("mode") == "状態"  # 完全一致を優先
    assert names.lookup(" speed") == ""  # 空白は無視しない


def test_aux_columns_are_kept_and_matched_exactly(tmp_path: Path):
    (tmp_path / "ev_1.csv").write_text(" date,event,Level\n09:01,a,1\n", encoding="utf-8")
    (tmp_path / "ev_2.csv").write_text(" date,event,level\n09:03,b,2\n", encoding="utf-8")
    aux = load_aux(tmp_path, "ev_#.csv")
    assert aux.columns == [" date", "event", "Level", "level"]  # Level と level は別の列
    assert aux.rows == [["09:01", "a", "1", ""], ["09:03", "b", "", "2"]]

    data = TableData([["date", "x", "y"], ["09:00", "1", "2"], ["09:05", "3", "4"]], 3)
    # 名前が違うキー列も、指定すれば同じ列として扱う
    settings = AuxSettings(file_name="ev_#.csv", main_key="date", aux_key=" date", hidden_columns=("level",))
    view = build_aux_view(data, aux, settings)
    assert (view.problem, view.main_key, view.aux_key) == ("", 0, 0)
    assert view.shown == (1, 2)  # level だけ表示しない（Level は表示する）

    view = build_aux_view(data, aux, AuxSettings(file_name="ev_#.csv", main_key="date"))
    assert (view.problem, view.aux_key) == ("", 0)  # 補助に "date" はない → 1 列目


def test_aux_duplicate_names_warn(tmp_path: Path):
    (tmp_path / "aux.csv").write_text("date,event,event\n09:01,a,b\n", encoding="utf-8")
    aux = load_aux(tmp_path, "aux.csv")
    assert any("aux.csv: 同じ名前の列があります" in w for w in aux.warnings)
    (tmp_path / "aux.csv").write_text("date,Event,event\n09:01,a,b\n", encoding="utf-8")
    assert not load_aux(tmp_path, "aux.csv").warnings


def test_header_quotes_names_with_spaces():
    assert show_column_name("date") == "date"
    assert show_column_name(" date") == '" date"'
    model = CsvTableModel(TableData([["no", "a", "b", "date", " date"], ["1", "", "", "", ""]], 5), [])
    assert [model.header_text(c) for c in range(5)] == ["no", "a", "b", "date", '" date"']


@pytest.fixture
def window(app, tmp_path: Path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    win = MainWindow(settings)
    yield win
    win.close()
    win.deleteLater()
    flush_deleted_objects()


def test_window_warns_only_identical_names(window, tmp_path: Path):
    folder = tmp_path / "dup"
    folder.mkdir()
    (folder / "OC_1.csv").write_text("id,Date,date\n1,a,b\n", encoding="utf-8")
    window.open_folder(folder)
    assert "同じ名前の列" not in window.warning_label.text()
    (folder / "OC_1.csv").write_text("id,date,date\n1,a,b\n", encoding="utf-8")
    window.reload()
    assert "同じ名前の列があります" in window.warning_label.text()


def test_settings_key_combo_keeps_spaces(app):
    from csv_viewer.column_names import CSourceSpec
    from csv_viewer.settings_dialog import SettingsDialog

    dialog = SettingsDialog(
        10, 9, "", CSourceSpec(), [],
        aux_settings=AuxSettings("aux.csv", aux_key=" date"),
        aux_columns=[" date", "event"],
        main_columns=["date", "x"],
    )
    combo = dialog.aux_key_combo
    assert [combo.itemText(i) for i in range(combo.count())] == ["", '" date"', "event"]
    assert combo.currentText() == '" date"'
    assert dialog.aux_settings().aux_key == " date"  # 引用符は外し、空白は残す
    combo.setEditText(" typed ")
    assert dialog.aux_settings().aux_key == " typed "  # 手で書いた名前もそのまま
    combo.setEditText("   ")
    assert dialog.aux_settings().aux_key == ""
