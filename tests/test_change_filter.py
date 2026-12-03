"""変化フィルタ：上の行から値が変わった行だけを表示する。"""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt

from conftest import flush_deleted_objects
from csv_viewer.change_filter_dialog import EXCLUDE_FORMAT, ChangeFilterDialog
from csv_viewer.column_sets import ColumnSet, export_text, parse_import_text
from csv_viewer.main_window import MainWindow
from csv_viewer.settings import AppSettings
from csv_viewer.table_data import TableData, changed_positions, same_value
from csv_viewer.table_model import CHANGED_ROLE

# 先頭 3 列（no・time・label）は固定列。tick は毎行変わる。
RAW = [
    ["no", "time", "label", "tick", "speed", "mode", "note"],
    ["1", "t1", "a", "100", "1,000", "ON", ""],
    ["2", "t2", "b", "101", "1000", "ON", ""],  # speed は数値として同じ
    ["3", "t3", "c", "102", "1000.0", "OFF", ""],  # mode が変わる
    ["4", "t4", "d", "103", "1000", "OFF", ""],
    ["5", "t5", "e", "104", "1200", "OFF", "x"],  # speed と note が変わる
    ["6", "t6", "f", "105", "1200", "OFF", ""],  # note が空欄に戻る
]


def make() -> TableData:
    return TableData([list(r) for r in RAW], 7)


def test_same_value_numbers_and_blank():
    assert same_value("1,000", "1000")
    assert same_value("1.0", "1")
    assert same_value(" 5", "5")
    assert same_value("01", "1")
    assert not same_value("12", "21")
    assert not same_value("", "0")
    assert not same_value("ON", "on")
    assert not same_value("", "x")


def test_column_changes_and_rate():
    data = make()
    changes = [changed_positions(flags) for flags in data.column_changes()]
    assert changes[3] == frozenset({1, 2, 3, 4, 5})  # tick は毎行
    assert changes[4] == frozenset({4})  # 1,000 → 1000 → 1000.0 は変化なし
    assert changes[5] == frozenset({2})
    assert changes[6] == frozenset({4, 5})  # 空欄 → x → 空欄
    assert data.change_rate(3) == 1.0
    assert data.change_rate(4) == pytest.approx(0.2)


def test_compared_columns_skip_fixed_and_excluded():
    data = make()
    assert data.compared_columns([]) == [3, 4, 5, 6]
    assert data.compared_columns(["tick", "missing"]) == [4, 5, 6]


def test_row_order_with_change_filter():
    data = make()
    assert data.row_order(data.compared_columns([])) == [0, 1, 2, 3, 4, 5]  # tick のせいで全部
    assert data.row_order(data.compared_columns(["tick"])) == [0, 2, 4, 5]  # 先頭はいつも
    assert data.row_order(data.compared_columns(["tick", "speed", "mode", "note"])) == [0]


def test_short_tables():
    assert TableData([], 0).row_order([]) == []
    one = TableData([["a", "b", "c", "d"], ["1", "2", "3", "4"]], 4)
    assert one.row_order(one.compared_columns([])) == [0]
    assert one.change_rate(3) == 0.0


def test_export_import_uses_own_format():
    text = export_text([ColumnSet("毎回", ["tick"])], EXCLUDE_FORMAT)
    assert parse_import_text(text, EXCLUDE_FORMAT, "除外リスト")[0].columns == ["tick"]
    with pytest.raises(ValueError, match="除外リストのファイルではありません"):
        parse_import_text(export_text([ColumnSet("x", [])]), EXCLUDE_FORMAT, "除外リスト")


def test_settings_round_trip(tmp_path: Path):
    path = tmp_path / "c.toml"
    s = AppSettings(path)
    s.set_exclude_sets([ColumnSet("毎回", ["tick", "時刻"])])
    s.active_exclude_set = "毎回"
    again = AppSettings(path)
    assert again.exclude_sets() == [ColumnSet("毎回", ["tick", "時刻"])]
    assert again.active_exclude_set == "毎回"


# ---- ダイアログ ----


def excluded(dialog, checked_only=False):
    return dialog._excluded_names(checked_only)


def test_dialog_auto_detect_checks_candidates(app):
    dialog = ChangeFilterDialog([], "", make(), file_label="OC_1.csv")
    assert [s.name for s in dialog.sets()] == ["除外リスト1"]  # 空なら 1 つ用意する
    assert dialog.available.rowCount() == 4  # 固定列は出さない
    assert dialog.available.item(0, 1).text() == "tick"  # 変化率の高い順

    dialog.threshold.setValue(90)
    assert dialog.auto_detect() == ["tick"]
    dialog.threshold.setValue(30)
    assert dialog.auto_detect() == ["note"]  # tick は入れ済み
    assert excluded(dialog) == ["tick", "note"]

    dialog.excluded.item(1).setCheckState(Qt.CheckState.Unchecked)  # note はやめる
    dialog.accept()
    assert dialog.sets()[0].columns == ["tick"]
    assert dialog.active_name() == "除外リスト1"


def test_dialog_switching_sets_keeps_edits(app, monkeypatch):
    sets = [ColumnSet("A", ["tick"]), ColumnSet("B", ["gone"])]
    dialog = ChangeFilterDialog(sets, "B", make())
    assert dialog.set_combo.currentText() == "B"
    assert "このファイルにはない列" in dialog.excluded.item(0).text()

    dialog.set_combo.setCurrentIndex(0)
    dialog.search.setText("mode")
    dialog._add_selected()  # 検索して Enter と同じ（見えている先頭の列）
    assert excluded(dialog) == ["tick", "mode"]

    dialog.set_combo.setCurrentIndex(1)
    assert excluded(dialog) == ["gone"]
    dialog._move_set(-1)
    assert [s.name for s in dialog.sets()] == ["B", "A"]
    assert dialog.sets()[1].columns == ["tick", "mode"]

    monkeypatch.setattr(dialog, "_ask_name", lambda title, text: "C")
    dialog._new_set()
    assert dialog.active_name() == "C" and excluded(dialog) == []
    dialog._delete_set()
    assert [s.name for s in dialog.sets()] == ["B", "A"]


def test_dialog_import_export(app, tmp_path: Path, monkeypatch):
    dialog = ChangeFilterDialog([ColumnSet("A", ["tick"])], "A", make())
    path = tmp_path / "ex.json"
    assert dialog.export_to(path)
    assert '"csv_viewer.exclude_sets"' in path.read_text(encoding="utf-8")

    monkeypatch.setattr(dialog, "_ask_conflict", lambda names: "rename")
    assert dialog.import_from(path)
    assert [s.name for s in dialog.sets()] == ["A", "A (2)"]


def test_dialog_without_table(app):
    dialog = ChangeFilterDialog([ColumnSet("A", ["tick"])], "A", None)
    assert dialog.available.rowCount() == 0
    assert not dialog.detect_button.isEnabled()
    assert dialog.sets()[0].columns == ["tick"]


# ---- メインウィンドウ ----


@pytest.fixture
def window(app, tmp_path: Path):
    settings = AppSettings(tmp_path / "settings.toml")
    win = MainWindow(settings)
    yield win
    win.close()
    win.deleteLater()
    flush_deleted_objects()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    text = "\n".join(",".join(f'"{c}"' if "," in c else c for c in row) for row in RAW) + "\n"
    (data / "OC_1.csv").write_text(text, encoding="utf-8")
    (data / "OC_2.csv").write_text(text, encoding="utf-8")
    return data


def shown_rows(window):
    model = window.table.model()
    return [model.source_row(r) for r in range(model.rowCount())]


def test_window_toggle_exclude_set_and_status(window, folder):
    window.settings.set_exclude_sets([ColumnSet("毎回", ["tick"])])
    window._refresh_exclude_combo()
    window.open_folder(folder)
    assert not window.change_filter_action.isChecked()  # 起動時はオフ
    assert shown_rows(window) == [0, 1, 2, 3, 4, 5]

    window.change_filter_action.trigger()  # Ctrl+D と同じ
    assert window.change_filter_on
    assert shown_rows(window) == [0, 1, 2, 3, 4, 5]  # 除外なしでは tick が毎回変わる
    assert "変化あり 6 / 6 行" in window.status_label.text()

    window.exclude_combo.setCurrentIndex(1)
    window._on_exclude_combo_activated(1)
    assert window.settings.active_exclude_set == "毎回"
    assert shown_rows(window) == [0, 2, 4, 5]
    assert "変化あり 4 / 6 行" in window.status_label.text()

    window.filter_edit.setText("NOTE")  # 列名フィルタ: 表示している列（note）だけを比べる
    window._flush_filter()
    assert shown_rows(window) == [0, 4, 5]
    assert "（列名フィルタ中）" in window.status_label.text()
    assert "表示 4 / 7 列" in window.status_label.text()

    window.tab_bar.setCurrentIndex(1)  # オン／オフは全タブ共通
    assert shown_rows(window) == [0, 2, 4, 5]

    window.set_change_filter(False)
    assert shown_rows(window) == [0, 1, 2, 3, 4, 5]
    assert not window.change_filter_action.isChecked()
    window.tab_bar.setCurrentIndex(0)
    assert shown_rows(window) == [0, 1, 2, 3, 4, 5]  # 列名フィルタは行を減らさない


def test_changed_cells_are_marked_only_when_on(window, folder):
    window.settings.set_exclude_sets([ColumnSet("毎回", ["tick"])])
    window.set_active_exclude_set("毎回")
    window.open_folder(folder)
    model = window.table.model()
    speed = model.view_column(4)
    tick = model.view_column(3)
    assert not model.index(4, speed).data(CHANGED_ROLE)  # オフのときは目立たせない

    window.set_change_filter(True)
    model = window.table.model()
    row = shown_rows(window).index(4)
    assert model.index(row, speed).data(CHANGED_ROLE)
    assert not model.index(row, tick).data(CHANGED_ROLE)  # 除外した列は目立たせない
    assert not model.index(0, speed).data(CHANGED_ROLE)  # 先頭の行
    assert not model.index(row, model.view_column(5)).data(CHANGED_ROLE)  # mode は変わっていない


def test_highlight_marks_changed_cells_and_keeps_all_rows(window, folder):
    window.settings.set_exclude_sets([ColumnSet("毎回", ["tick"])])
    window.set_active_exclude_set("毎回")
    window.open_folder(folder)
    assert not window.change_highlight_action.isChecked()  # 起動時はオフ

    window.change_highlight_action.trigger()  # Ctrl+Shift+D と同じ
    assert window.change_highlight_on and not window.change_filter_on
    model = window.table.model()
    assert shown_rows(window) == [0, 1, 2, 3, 4, 5]  # 行は減らさない
    speed, tick, mode = model.view_column(4), model.view_column(3), model.view_column(5)
    assert model.index(4, speed).data(CHANGED_ROLE)  # 1000 → 1200
    assert not model.index(1, speed).data(CHANGED_ROLE)  # 1,000 と 1000 は同じ
    assert model.index(2, mode).data(CHANGED_ROLE)  # ON → OFF
    assert not model.index(1, tick).data(CHANGED_ROLE)  # 除外リストの列は強調しない
    assert not model.index(0, speed).data(CHANGED_ROLE)  # 先頭の行
    assert "6 行（変化したセルを強調）" in window.status_label.text()

    window.filter_edit.setText("note")  # 列名フィルタ中は表示している列だけを比べる
    window._flush_filter()
    model = window.table.model()
    assert shown_rows(window) == [0, 1, 2, 3, 4, 5]
    assert model.index(4, model.view_column(6)).data(CHANGED_ROLE)
    window.filter_edit.setText("")
    window._flush_filter()

    window.set_change_filter(True)  # 両方オン: 行は変化フィルタで減り、強調も続く
    model = window.table.model()
    assert shown_rows(window) == [0, 2, 4, 5]
    window.set_change_filter(False)
    assert shown_rows(window) == [0, 1, 2, 3, 4, 5]
    assert window.table.model().index(4, speed).data(CHANGED_ROLE)  # 強調はまだオン

    window.tab_bar.setCurrentIndex(1)  # オン／オフは全タブ共通
    assert window.table.model().index(4, speed).data(CHANGED_ROLE)

    window.set_change_highlight(False)
    assert not window.table.model().index(4, speed).data(CHANGED_ROLE)
    assert not window.change_highlight_action.isChecked()


def test_window_reload_and_new_window_start_off(window, folder, tmp_path):
    window.open_folder(folder)
    window.set_change_filter(True)
    window.reload()
    assert window.change_filter_on
    assert "変化あり" in window.status_label.text()

    window.settings.active_exclude_set = "ない名前"  # 消えたリストは除外なし扱い
    window._refresh_exclude_combo()
    assert window.exclude_combo.currentIndex() == 0
    assert window._change_excluded() == frozenset()


# ---- 列セットの列だけ ----


def test_compute_column_order_only_priority():
    from csv_viewer.table_data import compute_column_order

    columns = ["a", "b", "c", "d", "e", "f"]
    assert compute_column_order(columns, ["e", "x"], only_priority=True) == [0, 1, 2, 4]
    assert compute_column_order(columns, [], only_priority=True) == [0, 1, 2]


def column_names(window):
    model = window.table.model()
    return [model.column_name(c) for c in range(model.columnCount())]


def test_only_priority_hides_rest_and_limits_change_filter(window, folder):
    window.open_folder(folder)
    assert not window.only_priority_action.isEnabled()  # 優先列なしでは押せない
    window.set_only_priority(True)
    assert not window.only_priority_on

    window.set_priority(["mode", "tick"])
    window.only_priority_action.trigger()  # Ctrl+E と同じ
    assert window.only_priority_on
    assert column_names(window) == ["no", "time", "label", "mode", "tick"]
    assert "表示 5 / 7 列" in window.status_label.text()

    window.settings.set_exclude_sets([ColumnSet("毎回", ["tick"])])
    window.set_active_exclude_set("毎回")
    window.set_change_filter(True)
    assert shown_rows(window) == [0, 2]  # 表示している列（mode）だけを比べる。speed・note は見ない

    window.set_only_priority(False)
    assert shown_rows(window) == [0, 2, 4, 5]  # 全列（tick を除く）で比べる
    assert column_names(window)[-1] == "note"

    window.set_only_priority(True)
    window.tab_bar.setCurrentIndex(1)  # 全タブ共通
    assert column_names(window) == ["no", "time", "label", "mode", "tick"]

    window.clear_priority()  # 優先列を外すと自動でオフ
    assert not window.only_priority_on
    assert not window.only_priority_action.isChecked()
    assert len(column_names(window)) == 7


def test_exclude_combo_opens_editor_and_keeps_selection(window, monkeypatch):
    from csv_viewer.main_window import EDIT_EXCLUDE_ITEM

    window.settings.set_exclude_sets([ColumnSet("a", ["x"]), ColumnSet("b", ["y"])])
    window.settings.active_exclude_set = "b"
    window._refresh_exclude_combo()
    combo = window.exclude_combo
    last = combo.count() - 1
    assert combo.itemData(last) == EDIT_EXCLUDE_ITEM
    assert combo.currentIndex() == 2

    opened = []
    monkeypatch.setattr(window, "edit_change_filter", lambda: opened.append(1))
    combo.setCurrentIndex(last)
    window._on_exclude_combo_activated(last)
    assert opened and combo.currentIndex() == 2  # 選んでいた除外リストのまま
    assert window.settings.active_exclude_set == "b"
    assert window.change_settings_action.text() == "除外リストの編集…"
