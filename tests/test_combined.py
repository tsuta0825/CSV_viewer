"""全部つなげて表示（combined.py と、メインウィンドウでの動き）。"""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from conftest import flush_deleted_objects
from PySide6.QtCore import Qt

from csv_viewer.combined import SplitColors, TooLarge, combine_results, load_and_combine
from csv_viewer.loader import CsvFileEntry, LoadResult
from csv_viewer.main_window import MainWindow
from csv_viewer.settings import AppSettings


def result(rows):
    width = max(map(len, rows), default=0)
    return LoadResult([list(r) for r in rows], width, "UTF-8", ",")


def entry(number):
    return CsvFileEntry(number, Path(f"OC_{number}.csv"))


# ---- combined.py ----


def test_same_columns_are_stacked_in_order():
    table = combine_results([
        (entry(1), result([["a", "b"], ["1", "x"], ["2", "y"]])),
        (entry(2), result([["a", "b"], ["3", "z"]])),
    ])
    assert table.data.columns == ["a", "b"]
    assert table.data.rows == [["1", "x"], ["2", "y"], ["3", "z"]]
    assert [(p.start, p.row_count, p.present) for p in table.parts] == [(0, 2, None), (2, 1, None)]
    assert table.part_index(1) == 0 and table.part_index(2) == 1


def test_columns_are_united_in_first_seen_order():
    table = combine_results([
        (entry(1), result([["id", "a", "b"], ["1", "x", "y"]])),
        (entry(2), result([["id", "c", "a"], ["2", "z", "w"]])),
    ])
    assert table.data.columns == ["id", "a", "b", "c"]
    assert table.data.rows == [["1", "x", "y", ""], ["2", "w", "", "z"]]
    assert table.parts[0].present == frozenset({0, 1, 2})
    assert table.parts[1].present == frozenset({0, 1, 3})


def test_same_name_twice_in_a_file_stays_two_columns_and_is_warned():
    table = combine_results([
        (entry(1), result([["a", "a"], ["1", "2"]])),
        (entry(2), result([["a"], ["3"]])),
    ])
    assert table.data.columns == ["a", "a"]
    assert table.data.rows == [["1", "2"], ["3", ""]]
    assert any(w.startswith("OC_1.csv: 同じ名前の列") for w in table.warnings)


def test_changes_compare_across_file_boundary():
    table = combine_results([
        (entry(1), result([["k", "f", "x", "v"], ["1", "", "", "a"], ["2", "", "", "a"]])),
        (entry(2), result([["k", "f", "x", "v"], ["3", "", "", "a"], ["4", "", "", "b"]])),
    ])
    # 2 つ目のファイルの先頭の行は、前のファイルの最後の行と比べる（同じ値なので変化なし）。
    assert table.data.row_order(table.data.compared_columns([])) == [0, 3]


def test_too_large_and_cancel():
    items = [(entry(1), result([["a", "b"], ["1", "2"], ["3", "4"]]))]
    with pytest.raises(TooLarge):
        load_and_combine(items, max_cells=3)
    assert load_and_combine(items, cancelled=lambda: True) is None
    assert load_and_combine(items, max_cells=4).data.row_count == 2


def test_split_colors_write_to_each_file():
    table = combine_results([
        (entry(1), result([["a"], ["1"], ["2"]])),
        (entry(2), result([["a"], ["3"]])),
    ])
    first, second = {}, {1: "#000000"}
    colors = SplitColors(table.parts, [first, second])
    colors[2] = "#ff0000"
    colors[1] = "#00ff00"
    assert first == {1: "#00ff00"} and second == {0: "#ff0000", 1: "#000000"}
    assert colors.get(2) == "#ff0000" and 0 not in colors and len(colors) == 3
    del colors[1]
    assert first == {}
    colors.clear()
    assert second == {}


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
    (data / "OC_1.csv").write_text("id,date,name,score\n1,d1,a,10\n2,d2,b,10\n", encoding="utf-8")
    (data / "OC_2.csv").write_text("id,date,name,memo\n3,d3,c,x\n", encoding="utf-8")
    (data / "OC_3.csv").write_text("id,date,name,score\n4,d4,d,10\n5,d5,e,11\n", encoding="utf-8")
    return data


def combine(window):
    window.combined_action.trigger()
    window.wait_for_combine()


def cells(window, column):
    model = window.table.model()
    view_column = next(c for c in range(model.columnCount()) if model.column_name(c) == column)
    return [model.cell_text(r, view_column) for r in range(model.rowCount())]


def test_combined_view_stacks_all_files_and_goes_back(window, folder):
    window.open_folder(folder)
    window.tab_bar.setCurrentIndex(1)
    combine(window)
    model = window.table.model()
    assert window.combined_on and window.tab_bar.isHidden()
    assert cells(window, "id") == ["1", "2", "3", "4", "5"]
    assert [model.row_label(r) for r in range(5)] == ["1", "2", "3", "4", "5"]  # 連番
    assert [model.column_name(c) for c in range(model.columnCount())] == ["id", "date", "name", "score", "memo"]
    # その列がないファイルの行のセルは灰色
    score = 3
    assert model.is_absent(2, score) and not model.is_absent(0, score)
    assert model.data(model.index(2, score), Qt.ItemDataRole.BackgroundRole) is not None
    assert "全部 3 ファイル" in window.status_label.text()

    window.combined_action.trigger()
    assert not window.combined_on and not window.tab_bar.isHidden()
    assert window._current is window.states[1]  # 直前のタブに戻る


def test_location_jump_and_step_between_files(window, folder):
    window.open_folder(folder)
    combine(window)
    window.jump_edit.setText("3")
    window._jump_to_number()
    assert window.table.current_row() == 3
    assert window.location_label.text() == "OC_3.csv の 1 行目"
    window._step_tab(-1)
    assert window.table.current_row() == 2
    window._step_tab(1)
    window._step_tab(1)
    assert window.table.current_row() == 0  # 最後のファイルの次は最初のファイル


def test_change_filter_compares_across_files(window, folder):
    window.open_folder(folder)
    combine(window)
    window.settings.set_exclude_sets([])
    window.set_change_filter(True)
    # score は 10,10,(なし),10,11、memo は (なし),(なし),x,(なし),(なし)
    assert cells(window, "id") == ["1", "3", "4", "5"]


def test_manual_colors_are_shared_with_file_tabs(window, folder):
    window.open_folder(folder)
    combine(window)
    window.color_rows([3], "#ff0000")  # OC_3.csv の 1 行目
    assert window.states[2].manual_colors == {0: "#ff0000"}
    window.combined_action.trigger()
    window.tab_bar.setCurrentIndex(2)
    assert window.table.model().row_color(0) == "#ff0000"


def test_view_state_is_kept_and_reload_rebuilds(window, folder):
    window.open_folder(folder)
    combine(window)
    window.filter_edit.setText("score")
    window._flush_filter()
    window.combined_action.trigger()
    assert window.filter_edit.text() == ""
    combine(window)
    assert window.filter_edit.text() == "score"

    (folder / "OC_4.csv").write_text("id,date,name,score\n6,d6,f,12\n", encoding="utf-8")
    window.reload()
    window.wait_for_combine()
    assert window.combined_on and window.tab_bar.isHidden()
    assert cells(window, "id") == ["1", "2", "3", "4", "5", "6"]


def test_over_memory_limit_turns_off(window, folder, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "show", lambda self: None)
    window.open_folder(folder)
    window.max_cached_cells = 5
    combine(window)
    assert not window.combined_on and not window.tab_bar.isHidden()
    assert "メモリの上限" in window.statusBar().currentMessage()


def test_cancel_turns_off(window, folder):
    window.open_folder(folder)
    window.combined_action.trigger()
    window._combine_worker.requestInterruption()
    window.wait_for_combine()
    # 止めるのが間に合わなければ、そのままつながる
    assert window.combined_on == (window._combined_state is not None and window._combined_state.model is not None)


def test_aux_rows_all_go_into_combined_table(window, folder):
    from csv_viewer.aux_csv import AuxSettings

    (folder / "ev_1.csv").write_text("date,event\nd0,start\nd2,mid\nd9,end\n", encoding="utf-8")
    window.open_folder(folder)
    window.set_aux_settings(AuxSettings("ev_#.csv", "date", "date", "", "補", ()))
    window.set_aux_insert(True)
    combine(window)
    model = window.table.model()
    labels = [model.row_label(r) for r in range(model.rowCount())]
    assert labels == ["補1", "1", "2", "補2", "3", "4", "5", "補3"]


def test_combined_option_is_remembered(app, tmp_path, folder, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "show", lambda self: None)
    path = tmp_path / "remember.toml"
    first = MainWindow(AppSettings(path))
    first.combined_action.trigger()  # フォルダを開く前でもオンにできる
    assert first.combined_on and AppSettings(path).combine_files
    first.close()
    first.deleteLater()

    win = MainWindow(AppSettings(path))
    try:
        assert win.combined_action.isChecked()
        win.open_folder(folder)
        win.wait_for_combine()
        assert win.table.model().rowCount() == 5 and win.tab_bar.isHidden()

        win.max_cached_cells = 5  # 上限超えでその場はオフに戻るが、覚えている設定は変えない
        win.reload()
        win.wait_for_combine()
        assert not win.combined_on and win.settings.combine_files

        win.max_cached_cells = 10_000
        win.open_folder(folder)  # フォルダを開き直すとまたつなげる
        win.wait_for_combine()
        assert win.combined_on and win.tab_bar.isHidden()

        win.combined_action.trigger()
        assert not AppSettings(path).combine_files
    finally:
        win.close()
        win.deleteLater()
        flush_deleted_objects()
