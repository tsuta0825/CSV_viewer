"""画面を出さずに（offscreen）メインウィンドウの動きを確かめる。"""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from conftest import flush_deleted_objects
from csv_viewer.column_sets import ColumnSet
from csv_viewer.main_window import MainWindow
from csv_viewer.settings import AppSettings


@pytest.fixture
def window(app, tmp_path: Path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    win = MainWindow(settings)
    yield win
    win.close()
    win.deleteLater()
    flush_deleted_objects()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    header = "id,date,name,city,score,memo\n"
    (data / "OC_1.csv").write_text(header + "1,d1,Bob,Tokyo,10,x\n2,d2,alice,Osaka,,y\n3,d3,Carol,Nagoya,9,z\n", encoding="utf-8")
    (data / "OC_2.csv").write_text(header + "1,d1,山田,東京,5,メモ\n", encoding="cp932")
    (data / "OC_10.csv").write_text("a;b;c;d\n1;2;3;4\n", encoding="utf-8")
    (data / "note.csv").write_text("x\n", encoding="utf-8")
    return data


def tab_labels(win):
    return [win.tab_bar.tabText(i) for i in range(win.tab_bar.count())]


def test_open_folder_shows_numbered_tabs_and_loads_lazily(window, folder):
    window.open_folder(folder)

    assert tab_labels(window) == ["1", "2", "10"]
    assert window.tab_bar.currentIndex() == 0
    assert window.states[0].result is not None
    assert window.states[1].result is None  # まだ開いていないタブは読まない
    model = window.table.model()
    assert model.rowCount() == 3 and model.columnCount() == 6
    assert window.table.left.isColumnHidden(3) and not window.table.left.isColumnHidden(2)
    assert window.table.right.isColumnHidden(2) and not window.table.right.isColumnHidden(3)


def test_sort_cycle_filter_and_state_kept_per_tab(window, folder):
    window.open_folder(folder)
    score = window.table.model().view_column(4)

    window._on_header_clicked(score)
    assert [window.table.model().cell_text(r, 0) for r in range(3)] == ["3", "1", "2"]
    window._on_header_clicked(score)
    assert [window.table.model().cell_text(r, 0) for r in range(3)] == ["1", "3", "2"]

    window.filter_edit.setText("OSAKA")
    window._flush_filter()
    assert window.table.model().rowCount() == 1

    window.tab_bar.setCurrentIndex(1)
    assert window.filter_edit.text() == ""
    assert window.table.model().cell_text(0, 2) == "山田"

    window.tab_bar.setCurrentIndex(0)
    state = window.states[0]
    assert window.filter_edit.text() == "OSAKA"
    assert (state.sort_column, state.sort_descending) == (4, True)

    window._on_header_clicked(score)  # 3 回目で元の順
    assert state.sort_column is None


def test_priority_columns_shared_and_persisted(window, folder):
    window.open_folder(folder)
    window.set_priority(["score", "missing", "id"])

    model = window.table.model()
    assert [model.column_name(c) for c in range(model.columnCount())] == [
        "id", "date", "name", "score", "city", "memo",
    ]
    assert window.settings.priority() == ["score", "missing", "id"]

    window.tab_bar.setCurrentIndex(1)
    model = window.table.model()
    assert model.column_name(3) == "score"


def view_column_names(window):
    model = window.table.model()
    return [model.column_name(c) for c in range(model.columnCount())]


def combo_texts(window):
    return [window.set_combo.itemText(i) for i in range(window.set_combo.count())]


def test_column_sets_switch_by_combo_and_shortcut(window, folder):
    window.settings.set_column_sets(
        [ColumnSet("金額", ["score", "memo"]), ColumnSet("場所", ["city", "ない列"])]
    )
    window._refresh_set_combo()
    window.open_folder(folder)
    assert combo_texts(window) == ["優先列なし   Ctrl+0", "金額   Ctrl+1", "場所   Ctrl+2"]
    assert window.set_combo.currentIndex() == 0

    window._on_set_combo_activated(1)
    assert view_column_names(window)[3:5] == ["score", "memo"]
    assert window.set_combo.currentIndex() == 1

    window.apply_column_set(1)  # Ctrl+2。ない列は無視
    assert view_column_names(window)[3] == "city"
    assert "ない列" in window.statusBar().currentMessage()

    window.tab_bar.setCurrentIndex(1)  # 全タブに効く
    assert view_column_names(window)[3] == "city"

    window.clear_priority()  # Ctrl+0
    assert view_column_names(window) == ["id", "date", "name", "city", "score", "memo"]
    assert window.set_combo.currentIndex() == 0

    window.set_priority(["memo"])  # どのセットとも違う並び
    assert window.set_combo.currentIndex() == -1

    window.apply_column_set(5)  # ないセット
    assert window.settings.priority() == ["memo"]


def test_save_column_set(window, folder, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    window.open_folder(folder)
    window.set_priority(["score"])
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("スコア", True)))
    window.save_column_set()
    assert window.settings.column_sets() == [ColumnSet("スコア", ["score"])]
    assert window.set_combo.currentIndex() == 1

    # 同じ名前で別の並び → 上書きの確認で「はい」
    window.set_priority(["memo", "score"])
    monkeypatch.setattr(
        QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    )
    window.save_column_set()
    assert window.settings.column_sets() == [ColumnSet("スコア", ["memo", "score"])]

    # Ctrl+0 で外してから Ctrl+1 で戻す
    window.clear_priority()
    window.apply_column_set(0)
    assert view_column_names(window)[3:5] == ["memo", "score"]


def test_copy_selection_as_tsv(window, folder):
    window.open_folder(folder)
    view = window.table.right
    model = window.table.model()
    selection = view.selectionModel()
    from PySide6.QtCore import QItemSelection, QItemSelectionModel

    selection.select(
        QItemSelection(model.index(0, 3), model.index(1, 4)), QItemSelectionModel.SelectionFlag.Select
    )
    window.table.copy_selection()

    assert QGuiApplication.clipboard().text() == "Tokyo\t10\r\nOsaka\t"


def test_row_header_selects_whole_row(window, folder):
    window.open_folder(folder)
    window.table.left.selectRow(1)
    assert window.table.selected_tsv() == "2\td2\talice\tOsaka\t\ty"


def test_reload_keeps_state_and_picks_up_new_files(window, folder):
    window.open_folder(folder)
    window.tab_bar.setCurrentIndex(2)
    window._on_header_clicked(0)
    (folder / "OC_3.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (folder / "OC_2.csv").unlink()

    window.reload()

    assert tab_labels(window) == ["1", "3", "10"]
    assert window.tab_bar.currentIndex() == 2
    assert window.states[2].sort_column == 0
    assert window.states[0].result is None  # 読み直しは開いたときに


def loaded_numbers(window):
    return [s.entry.number for s in window.states if s.result is not None]


def test_old_tabs_are_discarded_over_cache_limit(window, tmp_path):
    folder = tmp_path / "many"
    folder.mkdir()
    for n in range(1, 6):  # 各 10 行×4 列 = 40 セル
        rows = "\n".join(f"{n}{r},{r},x,{9 - r}" for r in range(10))
        (folder / f"OC_{n}.csv").write_text("a,b,c,d\n" + rows + "\n", encoding="utf-8")
    window.max_cached_cells = 100  # 2 タブ分（80 セル）まで残る
    window.open_folder(folder)

    window.tab_bar.setCurrentIndex(1)
    window._on_header_clicked(3)  # タブ 2 を d 列でソート
    window.filter_edit.setText("x")
    window._flush_filter()
    window.tab_bar.setCurrentIndex(2)
    assert loaded_numbers(window) == [2, 3]  # 一番古いタブ 1 を捨てた

    window.tab_bar.setCurrentIndex(0)  # タブ 1 は読み直し、今度は 2 を捨てる
    assert loaded_numbers(window) == [1, 3]

    window.tab_bar.setCurrentIndex(1)  # 捨てたタブに戻ってもソート・フィルタは残る
    state = window.states[1]
    assert (state.sort_column, state.filter_text) == (3, "x")
    assert window.filter_edit.text() == "x"
    assert window.table.model().cell_text(0, 0) == "29"  # d 列の昇順（d=0 の行）
    assert loaded_numbers(window) == [1, 2]


def test_current_tab_is_kept_even_if_over_limit(window, folder):
    window.max_cached_cells = 1
    window.open_folder(folder)
    window.tab_bar.setCurrentIndex(1)
    assert loaded_numbers(window) == [2]
    assert window.table.model().rowCount() == 1


def test_cache_limit_setting(tmp_path):
    qs = QSettings(str(tmp_path / "c.ini"), QSettings.Format.IniFormat)
    assert AppSettings(qs).cache_limit_mb == 1000
    qs.setValue("cache_limit_mb", "2500")
    assert AppSettings(qs).cache_limit_mb == 2500
    qs.setValue("cache_limit_mb", "abc")
    assert AppSettings(qs).cache_limit_mb == 1000
    qs.setValue("cache_limit_mb", "5")
    assert AppSettings(qs).cache_limit_mb == 100


def background(window, view_row):
    from PySide6.QtCore import Qt

    brush = window.table.model().index(view_row, 0).data(Qt.ItemDataRole.BackgroundRole)
    return brush.color().name() if brush is not None else None


def test_color_rules_apply_to_all_tabs_and_persist(window, folder):
    from csv_viewer.coloring import ColorRule, Condition

    window.open_folder(folder)
    window.set_color_rules([ColorRule("大阪", "#ffcc00", [Condition("city", "equals", "osaka")])])
    assert [background(window, r) for r in range(3)] == [None, "#ffcc00", None]
    assert window.settings.color_rules()[0].name == "大阪"

    window._on_header_clicked(window.table.model().view_column(4))  # ソートしても色は行に付いていく
    names = [window.table.model().cell_text(r, 2) for r in range(3)]
    assert background(window, names.index("alice")) == "#ffcc00"

    window.tab_bar.setCurrentIndex(1)  # 別タブ（大阪の行なし）
    assert background(window, 0) is None


def test_manual_colors_win_over_rules_and_clear_on_reload(window, folder):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMenu

    from csv_viewer.coloring import ColorRule, Condition

    window.open_folder(folder)
    window.set_color_rules([ColorRule("全部", "#cccccc", [Condition("id", "not_empty")])])
    window.color_rows([0, 2], "#ff0000")
    assert [background(window, r) for r in range(3)] == ["#ff0000", "#cccccc", "#ff0000"]
    fg = window.table.model().index(0, 0).data(Qt.ItemDataRole.ForegroundRole)
    assert fg.color().name() == "#ffffff"  # 濃い背景には白い文字

    menu = QMenu()
    window._add_row_color_actions(menu, [0])
    texts = [a.text() for a in menu.actions()]
    assert "この行を前回の色で塗る" in texts and "この行の手動の色を外す" in texts

    window.color_rows([2], None)
    assert background(window, 2) == "#cccccc"

    window.tab_bar.setCurrentIndex(1)
    window.tab_bar.setCurrentIndex(0)  # タブを移っても残る
    assert background(window, 0) == "#ff0000"

    window.reload()
    assert background(window, 0) == "#cccccc"


def test_manual_colors_survive_cache_eviction(window, folder):
    window.max_cached_cells = 1
    window.open_folder(folder)
    window.color_rows([1], "#00ff00")
    window.tab_bar.setCurrentIndex(1)
    assert window.states[0].result is None  # データは捨てた
    window.tab_bar.setCurrentIndex(0)
    assert background(window, 1) == "#00ff00"


def test_folder_without_matches_shows_message(window, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    window.open_folder(empty)
    assert window.tab_bar.count() == 0
    assert "見つかりませんでした" in window.placeholder.text()


def test_jump_to_number(window, folder):
    window.open_folder(folder)
    window.jump_edit.setText("10")
    window._jump_to_number()
    assert window.tab_bar.currentIndex() == 2
