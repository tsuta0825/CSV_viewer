"""試験パターン（xlsm）の取り込み。"""

import datetime as dt
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from conftest import flush_deleted_objects
from openpyxl import Workbook

from csv_viewer.main_window import MainWindow
from csv_viewer.pattern_import import (
    PatternError,
    PatternSettings,
    cell_name,
    load_pattern,
    parse_cell,
    pattern_rows,
    seconds_of_cell,
    seconds_of_text,
)
from csv_viewer.settings import AppSettings
from csv_viewer.table_data import TableData


def make_pattern(path: Path, sheet_title="試験", time_cell="B12", column_cell="D8") -> Path:
    """B12 から下に時刻、D8 から右に列名、その交わるところに値を書いた xlsm を作る。"""
    book = Workbook()
    book.active.title = "表紙"
    sheet = book.create_sheet(sheet_title, 0) if sheet_title else book.active
    (t_row, t_col), (n_row, n_col) = parse_cell(time_cell), parse_cell(column_cell)
    times = [dt.time(9, 1, 20), 0.5, "9:01:22", dt.datetime(2026, 12, 1, 23, 59, 59), "メモ"]
    for i, value in enumerate(times):
        sheet.cell(t_row + i, t_col, value)
    for i, name in enumerate(["speed", "mode", "unused", 12.0]):
        sheet.cell(n_row, n_col + i, name)
    sheet.cell(n_row, n_col + 5, "空欄の後ろは読まない")
    sheet.cell(t_row, n_col, 100)  # speed
    sheet.cell(t_row + 2, n_col + 1, "ON")  # mode
    sheet.cell(t_row + 3, n_col + 3, 0)  # 12（0 も値）
    sheet.cell(t_row + 6, t_col, dt.time(10, 0, 0))  # 空欄の後ろは読まない
    book.save(path)
    return path


def test_cells_and_times():
    assert parse_cell("b12") == (12, 2) and parse_cell("AA1") == (1, 27)
    assert parse_cell("12B") is None and parse_cell("A0") is None
    assert cell_name(12, 2) == "B12" and cell_name(1, 27) == "AA1"
    assert seconds_of_text("2026-12-01 09:01:20.987") == 9 * 3600 + 60 + 20  # 切り捨て
    assert seconds_of_text("9:01") == 9 * 3600 + 60
    assert seconds_of_text("abc") is None and seconds_of_text("25:00:00") is None
    # Excel の小数の時刻のずれは丸める
    assert seconds_of_cell(dt.time(9, 1, 19, 999_999)) == 9 * 3600 + 60 + 20
    assert seconds_of_cell((9 * 3600 + 60 + 20) / 86400 - 1e-9) == 9 * 3600 + 60 + 20
    assert seconds_of_cell(45000.25) == 6 * 3600  # 日付つきの数値は時刻の部分だけ


def test_load_pattern_reads_used_columns_and_all_times(tmp_path):
    pattern = load_pattern(make_pattern(tmp_path / "p.xlsm"), PatternSettings())
    assert pattern.columns == ["speed", "mode", "12"]  # 値のない unused は取り出さない
    assert pattern.times == [9 * 3600 + 80, 12 * 3600, 9 * 3600 + 82, 86399]
    assert any("B16" in w and "メモ" in w for w in pattern.warnings)


def test_load_pattern_settings_and_errors(tmp_path):
    path = make_pattern(tmp_path / "p.xlsm", sheet_title="", time_cell="C5", column_cell="E2")
    pattern = load_pattern(path, PatternSettings(sheet="表紙", time_cell="C5", column_cell="E2"))
    assert pattern.columns == ["speed", "mode", "12"]
    with pytest.raises(PatternError, match="シート「なし」"):
        load_pattern(path, PatternSettings(sheet="なし"))
    with pytest.raises(PatternError, match="列名がありません"):
        load_pattern(path, PatternSettings(sheet="表紙"))
    with pytest.raises(PatternError, match="xlsm ではありません"):
        load_pattern(tmp_path / "p.xlsx", PatternSettings())


def test_pattern_rows_match_by_second():
    data = TableData(
        [["date", "v"], ["2026-12-01 09:01:19.999", "a"], ["2026-12-01 09:01:20.000", "b"],
         ["2026-12-02 09:01:20.987", "c"], ["09:01:21", "d"], ["", "e"]],
        2,
    )
    assert pattern_rows(data, 0, frozenset({9 * 3600 + 80})) == {1, 2}
    assert pattern_rows(data, None, frozenset({9 * 3600 + 80})) == frozenset()


# ---- メインウィンドウ ----


@pytest.fixture
def window(app, tmp_path: Path):
    win = MainWindow(AppSettings(tmp_path / "settings.toml"))
    yield win
    win.close()
    win.deleteLater()
    flush_deleted_objects()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    (data / "OC_1.csv").write_text(
        "id,date,name,mode,speed,12\n"
        "1,2026-12-01 09:01:19.5,a,OFF,1,x\n"
        "2,2026-12-01 09:01:20.1,b,OFF,1,x\n"
        "3,2026-12-01 09:01:20.9,c,ON,1,x\n"
        "4,2026-12-01 09:01:22.0,d,ON,2,x\n",
        encoding="utf-8",
    )
    return data


def test_import_sets_priority_and_colors_rows(window, folder, tmp_path):
    from csv_viewer.coloring import ColorRule, Condition

    window.open_folder(folder)
    window.settings.set_pattern_settings(PatternSettings(time_column="date", color="#123456"))
    window.set_color_rules([ColorRule("r", "#ff0000", [Condition("name", "equals", "b")])])
    assert window.import_test_pattern(make_pattern(tmp_path / "p.xlsm"))
    assert window.settings.priority() == ["speed", "mode", "12"]
    assert window.settings.column_sets() == []  # 列セットには足さない
    assert window.set_combo.currentIndex() == -1  # 未保存の並び
    model = window.table.model()
    assert model.pattern_rows == {1, 2, 3}
    assert [model.row_color(r) for r in range(4)] == [None, "#123456", "#123456", "#123456"]  # ルールより強い
    window.color_rows([1], "#00ff00")
    assert model.row_color(1) == "#00ff00"  # 手でつけた色の方が強い
    assert "試験パターン: 時刻 2 / 4 個が当てはまる" in window.status_label.text()

    window.clear_test_pattern()
    assert model.pattern_rows == frozenset() and model.row_color(2) is None
    assert not window.clear_pattern_action.isEnabled()


def test_time_column_defaults_to_aux_key_and_pattern_waits_for_folder(window, folder, tmp_path):
    from csv_viewer.aux_csv import AuxSettings

    window.settings.set_aux_settings(AuxSettings(main_key="date"))
    assert window.import_test_pattern(make_pattern(tmp_path / "p.xlsm"))  # フォルダを開く前
    window.open_folder(folder)
    assert window.table.model().pattern_rows == {1, 2, 3}


def test_bad_file_shows_message(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: shown.append(args[2]))
    broken = tmp_path / "broken.xlsm"
    broken.write_bytes(b"not a zip")
    assert not window.import_test_pattern(broken)
    assert shown and "開けませんでした" in shown[0]


def test_pattern_settings_are_saved(tmp_path):
    path = tmp_path / "s.toml"
    settings = AppSettings(path)
    settings.set_pattern_settings(PatternSettings(" シート ", "c5", "E2", " time", "#ABCDEF"))
    again = AppSettings(path).pattern_settings()
    assert again == PatternSettings(" シート ", "C5", "E2", " time", "#abcdef")
    path.write_text('[test_pattern]\ntime_cell = "12B"\ncolor = "red"\n', encoding="utf-8")
    assert AppSettings(path).pattern_settings() == PatternSettings()


def test_dropping_xlsm_imports_pattern(window, folder, tmp_path):
    from PySide6.QtCore import QMimeData, QUrl

    path = make_pattern(tmp_path / "p.xlsm")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])

    class Event:
        def mimeData(self):
            return mime

    assert window._dropped_pattern(Event()) == path
    mime.setUrls([QUrl.fromLocalFile(str(folder))])
    assert window._dropped_pattern(Event()) is None
