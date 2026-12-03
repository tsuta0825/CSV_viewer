"""試験パターン（xlsm）の取り込み。"""

import datetime as dt
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from conftest import flush_deleted_objects
from openpyxl import Workbook

from csv_viewer.column_names import CSourceSpec
from csv_viewer.main_window import MainWindow
from csv_viewer.pattern_import import (
    PatternError,
    PatternSettings,
    SpecialColumn,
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
    assert pattern_rows(data, 0, frozenset({9 * 3600 + 80})) == {1: 9 * 3600 + 80, 2: 9 * 3600 + 80}
    assert pattern_rows(data, None, frozenset({9 * 3600 + 80})) == {}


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
    assert set(model.pattern_rows) == {1, 2, 3}
    assert [model.row_color(r) for r in range(4)] == [None, "#123456", "#123456", "#123456"]  # ルールより強い
    window.color_rows([1], "#00ff00")
    assert model.row_color(1) == "#00ff00"  # 手でつけた色の方が強い
    assert "試験パターン: 時刻 2 / 4 個が当てはまる" in window.status_label.text()

    window.clear_test_pattern()
    assert model.pattern_rows == {} and model.row_color(2) is None
    assert not window.clear_pattern_action.isEnabled()


def test_time_column_defaults_to_aux_key_and_pattern_waits_for_folder(window, folder, tmp_path):
    from csv_viewer.aux_csv import AuxSettings

    window.settings.set_aux_settings(AuxSettings(main_key="date"))
    assert window.import_test_pattern(make_pattern(tmp_path / "p.xlsm"))  # フォルダを開く前
    window.open_folder(folder)
    assert set(window.table.model().pattern_rows) == {1, 2, 3}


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


# ---- 特殊な列 ----


def test_value_key_normalizes():
    from csv_viewer.pattern_import import value_key

    assert value_key(" ON ") == "ON"
    assert value_key(1) == value_key(1.0) == value_key("1.0") == value_key(" 1 ") == "1"
    assert value_key(0.5) == value_key("0.50") == "0.5"
    assert value_key("1_0") == "1_0" and value_key("nan") == "nan" and value_key(None) == ""


def make_special_pattern(path):
    """時刻 9:01:20・9:01:21・9:01:22・9:01:23、列 speed（ふつう）・mode と judge（特殊な列）。"""
    book = Workbook()
    sheet = book.active
    for i, second in enumerate(range(20, 24)):
        sheet.cell(12 + i, 2, dt.time(9, 1, second))
    for i, name in enumerate(["speed", "mode", "judge"]):
        sheet.cell(8, 4 + i, name)
    sheet["D12"] = 1
    sheet["E12"] = "ON"  # mode: ON
    sheet["F12"] = "NG"  # judge も値があるが、mode が上なので mode の色
    sheet["E13"] = " OFF "
    sheet["E14"] = "???"  # 一覧にない値 → judge を見る
    sheet["F14"] = 1.0
    book.save(path)
    return path


SPECIAL = (
    SpecialColumn("mode", (("ON", "#ff0000"), ("OFF", "#888888"))),
    SpecialColumn("judge", (("NG", "#0000ff"), ("1", "#00ff00"))),
)


def test_special_columns_color_by_value_and_are_not_priority(tmp_path):
    settings = PatternSettings(color="#cccccc", special=SPECIAL)
    pattern = load_pattern(make_special_pattern(tmp_path / "s.xlsm"), settings)
    assert pattern.columns == ["speed"]  # 特殊な列は優先列に入れない
    base = 9 * 3600 + 60
    assert pattern.time_colors(settings) == {
        base + 20: "#ff0000",  # mode ON（judge より優先）
        base + 21: "#888888",  # " OFF " は空白を無視
        base + 22: "#00ff00",  # mode は一覧にない値 → judge の 1.0 は 1 と同じ
        base + 23: "#cccccc",  # 値なし → 標準の色
    }
    assert pattern.special_summary(settings) == [
        "特殊な列 mode: ON 1 個・OFF 1 個・一覧にない値 1 個",
        "特殊な列 judge: NG 1 個・1 1 個",
    ]


def test_special_settings_round_trip_and_hand_edit(tmp_path):
    path = tmp_path / "s.toml"
    AppSettings(path).set_pattern_settings(PatternSettings(special=SPECIAL))
    assert AppSettings(path).pattern_settings().special == SPECIAL
    assert '[[test_pattern.special]]' in path.read_text(encoding="utf-8")
    path.write_text(
        '[[test_pattern.special]]\ncolumn = "mode"\ncolors = { "ON" = "#FF0000", "on " = "#00ff00", "1" = "bad", "1.0" = "#111111" }\n'
        '[[test_pattern.special]]\ncolumn = ""\n',
        encoding="utf-8",
    )
    assert AppSettings(path).pattern_settings().special == (
        SpecialColumn("mode", (("ON", "#ff0000"), ("on ", "#00ff00"), ("1.0", "#111111"))),
    )


def test_settings_dialog_edits_special_columns(app, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    from csv_viewer.settings_dialog import SettingsDialog

    dialog = SettingsDialog(9, 9, "", CSourceSpec(), [], pattern_settings=PatternSettings(special=SPECIAL))
    assert dialog.special_list.count() == 2 and dialog.special_table.rowCount() == 2
    dialog.special_list.setCurrentRow(1)
    dialog.special_table.item(0, 0).setText("NG2")
    dialog._move_special(-1)  # judge を上へ
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("level", True))
    dialog._add_special()
    dialog._add_special_value()
    dialog.special_table.item(0, 0).setText("high")
    dialog._add_special_value()  # 値が空のものは捨てる
    special = dialog.pattern_settings().special
    assert [s.column for s in special] == ["judge", "mode", "level"]
    assert special[0].colors == (("NG2", "#0000ff"), ("1", "#00ff00"))
    assert special[2] == SpecialColumn("level", (("high", PatternSettings().color),))
    dialog.special_list.setCurrentRow(0)
    dialog._delete_special()
    assert [s.column for s in dialog.pattern_settings().special] == ["mode", "level"]
    dialog.deleteLater()


def test_window_colors_rows_by_special_value(window, folder, tmp_path):
    window.open_folder(folder)
    window.settings.set_pattern_settings(PatternSettings(time_column="date", color="#cccccc", special=SPECIAL))
    assert window.import_test_pattern(make_special_pattern(tmp_path / "s.xlsm"))
    model = window.table.model()
    # 行 1・2 は 9:01:20（mode ON）、行 3 は 9:01:22（judge 1）
    assert [model.row_color(r) for r in range(4)] == [None, "#ff0000", "#ff0000", "#00ff00"]
    assert "特殊な列 mode: ON 1 個" in window.statusBar().currentMessage()
    window.settings.set_pattern_settings(PatternSettings(time_column="date", color="#cccccc"))
    window._apply_pattern_all()  # 特殊な列を外すと標準の色
    assert [model.row_color(r) for r in range(4)] == [None, "#cccccc", "#cccccc", "#cccccc"]
