"""列名の扱い：読み込み時に前後の空白を取り、どの機能も同じルール（完全一致 → 大文字小文字を無視）で探す。"""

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
)
from csv_viewer.table_model import build_aux_view


def test_clean_header_strips_spaces_including_full_width():
    assert clean_header([" date", "name　", "  ", "x"], 5) == ["date", "name", "列3", "x", "列5"]
    data = TableData([[" date ", "id"], ["1", "2"]], 2)
    assert data.columns == ["date", "id"]


def test_find_column_rule():
    columns = ["Date", "date", "id"]
    assert find_column(columns, "date") == 1  # 完全一致を優先
    assert find_column(columns, "DATE") == 0  # 大文字小文字を無視するときは左の列
    assert find_column(columns, " id ") == 2  # 保存済みの名前の前後の空白も無視
    assert find_column(columns, "none") is None


def test_duplicate_name_warning():
    assert duplicate_name_warning(["date", "id"]) is None
    warning = duplicate_name_warning(["Date", "id", "date"])
    assert "Date / date" in warning


def test_every_feature_uses_the_same_rule():
    data = TableData([["no", "time", "label", "Speed", "MODE"], ["1", "a", "b", "10", "ON"]], 5)
    # 優先列
    assert compute_column_order(data.columns, [" speed"]) == [0, 1, 2, 3, 4]
    assert compute_column_order(data.columns, ["mode"]) == [0, 1, 2, 4, 3]
    # 変化フィルタの除外リスト
    assert data.compared_columns(["speed ", "Mode"]) == []
    # 色のルール
    rules = [ColorRule("r", "#ffcc00", [Condition("mode", "equals", "on")])]
    assert len(compile_rules(rules, data.columns)) == 1
    # 日本語名
    assert ColumnNames([(" speed", "速度")]).lookup("Speed") == "速度"


def test_aux_columns_are_stripped_and_matched_by_rule(tmp_path: Path):
    (tmp_path / "ev_1.csv").write_text(" Date ,event,Level\n09:01,a,1\n", encoding="utf-8")
    (tmp_path / "ev_2.csv").write_text("date,event,level\n09:03,b,2\n", encoding="utf-8")
    aux = load_aux(tmp_path, "ev_#.csv")
    assert aux.columns == ["Date", "event", "Level"]  # 同じルールで合わせてつなげる
    assert aux.rows == [["09:01", "a", "1"], ["09:03", "b", "2"]]
    assert not aux.warnings

    data = TableData([["date", "x", "y"], ["09:00", "1", "2"], ["09:05", "3", "4"]], 3)
    settings = AuxSettings(file_name="ev_#.csv", main_key="date", hidden_columns=("level",))
    view = build_aux_view(data, aux, settings)
    assert (view.problem, view.main_key, view.aux_key) == ("", 0, 0)
    assert view.shown == (1,)  # Level は表示しない（大文字小文字を無視）


def test_aux_duplicate_names_warn(tmp_path: Path):
    (tmp_path / "aux.csv").write_text("date,Event,event\n09:01,a,b\n", encoding="utf-8")
    aux = load_aux(tmp_path, "aux.csv")
    assert any("aux.csv: 同じ扱いになる列名" in w for w in aux.warnings)


@pytest.fixture
def window(app, tmp_path: Path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    win = MainWindow(settings)
    yield win
    win.close()
    win.deleteLater()
    flush_deleted_objects()


def test_window_warns_duplicate_names(window, tmp_path: Path):
    folder = tmp_path / "dup"
    folder.mkdir()
    (folder / "OC_1.csv").write_text("id,Date,date\n1,a,b\n", encoding="utf-8")
    window.open_folder(folder)
    assert "同じ扱いになる列名があります" in window.warning_label.text()
