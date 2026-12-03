"""画面を出さずに（offscreen）メインウィンドウの動きを確かめる。"""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from conftest import flush_deleted_objects
from csv_viewer.column_sets import ColumnSet
from csv_viewer.main_window import MainWindow
from csv_viewer.settings import AppSettings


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


def test_header_click_does_not_reorder_rows(window, folder):
    window.open_folder(folder)
    model = window.table.model()
    header = window.table.right.horizontalHeader()
    header.sectionClicked.emit(model.view_column(4))
    assert [model.cell_text(r, 0) for r in range(3)] == ["1", "2", "3"]
    assert not header.isSortIndicatorShown()


def column_names(window):
    model = window.table.model()
    return [model.column_name(c) for c in range(model.columnCount())]


def test_filter_kept_per_tab(window, folder):
    window.open_folder(folder)
    window.filter_edit.setText("CIT")  # 列名で絞り込む（大文字小文字は区別しない）。固定列は残す
    window._flush_filter()
    assert column_names(window) == ["id", "date", "name", "city"]
    assert window.table.model().rowCount() == 3  # 行は減らさない
    assert "表示 4 / 6 列（列名フィルタ中）" in window.status_label.text()

    window.tab_bar.setCurrentIndex(1)
    assert window.filter_edit.text() == ""
    assert len(column_names(window)) == 6

    window.tab_bar.setCurrentIndex(0)
    assert window.filter_edit.text() == "CIT"
    assert column_names(window) == ["id", "date", "name", "city"]


def test_column_filter_matches_japanese_names(window, folder):
    window.open_folder(folder)
    window.set_column_names([("score", "得点"), ("memo", "備考")])
    window.filter_edit.setText("得")
    window._flush_filter()
    assert column_names(window) == ["id", "date", "name", "score"]
    window.filter_edit.setText("zzz")  # 当てはまらなければ固定列だけ
    window._flush_filter()
    assert column_names(window) == ["id", "date", "name"]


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
    window.filter_edit.setText("zzz")
    window._flush_filter()
    (folder / "OC_3.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (folder / "OC_2.csv").unlink()

    window.reload()

    assert tab_labels(window) == ["1", "3", "10"]
    assert window.tab_bar.currentIndex() == 2
    assert window.states[2].filter_text == "zzz"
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
    window.filter_edit.setText("x")
    window._flush_filter()
    window.tab_bar.setCurrentIndex(2)
    assert loaded_numbers(window) == [2, 3]  # 一番古いタブ 1 を捨てた

    window.tab_bar.setCurrentIndex(0)  # タブ 1 は読み直し、今度は 2 を捨てる
    assert loaded_numbers(window) == [1, 3]

    window.tab_bar.setCurrentIndex(1)  # 捨てたタブに戻ってもフィルタは残る
    assert window.states[1].filter_text == "x"
    assert window.filter_edit.text() == "x"
    assert window.table.model().cell_text(0, 0) == "20"
    assert loaded_numbers(window) == [1, 2]


def test_current_tab_is_kept_even_if_over_limit(window, folder):
    window.max_cached_cells = 1
    window.open_folder(folder)
    window.tab_bar.setCurrentIndex(1)
    assert loaded_numbers(window) == [2]
    assert window.table.model().rowCount() == 1


def test_cache_limit_setting(tmp_path):
    path = tmp_path / "c.toml"
    assert AppSettings(path).cache_limit_mb == 1000
    for text, expected in (("2500", 2500), ('"abc"', 1000), ("5", 100)):
        path.write_text(f"[files]\ncache_limit_mb = {text}\n", encoding="utf-8")
        assert AppSettings(path).cache_limit_mb == expected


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

    window.filter_edit.setText("memo")  # 列名フィルタで列が減っても色は行に付いていく
    window._flush_filter()
    assert background(window, 1) == "#ffcc00"
    window.filter_edit.setText("")
    window._flush_filter()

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


def test_selection_current_cell_headers_and_tab_are_highlighted(window, folder):
    from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt

    from csv_viewer.highlight import colors

    window.resize(900, 400)
    window.show()
    window.open_folder(folder)
    view = window.table.right
    model = window.table.model()
    selection = view.selectionModel()
    selection.select(
        QItemSelection(model.index(0, 3), model.index(1, 4)),
        QItemSelectionModel.SelectionFlag.ClearAndSelect,
    )
    selection.setCurrentIndex(model.index(1, 4), QItemSelectionModel.SelectionFlag.NoUpdate)

    hheader, vheader = view.horizontalHeader(), window.table.left.verticalHeader()
    assert [hheader.is_section_highlighted(c) for c in (2, 3, 4, 5)] == [False, True, True, False]
    assert [vheader.is_section_highlighted(r) for r in (0, 1, 2)] == [True, True, False]

    image = view.viewport().grab().toImage()
    c = colors()
    selected = view.visualRect(model.index(0, 3))
    assert image.pixelColor(selected.center().x() + selected.width() // 3, selected.top() + 3) == c.selection
    current = view.visualRect(model.index(1, 4))
    assert image.pixelColor(current.left() + 1, current.center().y()) == c.current_border
    assert "QTabBar::tab:selected" in window.tab_bar.styleSheet()


def test_font_size_changes_rows_widths_and_persists(window, folder, tmp_path):
    window.open_folder(folder)
    table = window.table
    base = window.font_size
    height = table.left.verticalHeader().defaultSectionSize()
    width = table.right.columnWidth(3)

    window.step_font_size(4)
    assert table.font_point_size() == base + 4
    assert table.right.font().pointSizeF() == base + 4
    assert table.left.verticalHeader().defaultSectionSize() > height
    assert table.right.columnWidth(3) > width  # 列幅も比で広がる
    assert window.settings.font_size == base + 4

    window.tab_bar.setCurrentIndex(1)
    window.tab_bar.setCurrentIndex(0)
    assert table.font_point_size() == base + 4  # タブを移っても同じ

    window.set_font_size(999)  # 範囲外は上限で止まる
    assert table.font_point_size() == 32

    other = MainWindow(window.settings)
    assert other.table.font_point_size() == 32  # 次に起動したときも同じ
    other.deleteLater()


def test_font_size_setting_ignores_bad_values(tmp_path):
    path = tmp_path / "f.toml"
    assert AppSettings(path).font_size is None
    for bad in ('"abc"', "2", "100", "0"):
        path.write_text(f"[display]\nfont_size = {bad}\n", encoding="utf-8")
        assert AppSettings(path).font_size is None
    path.write_text("[display]\nfont_size = 12\n", encoding="utf-8")
    assert AppSettings(path).font_size == 12


def test_japanese_names_show_in_two_line_header_and_dialogs(window, folder, tmp_path):
    from PySide6.QtCore import Qt

    from csv_viewer.color_rules_dialog import ColorRulesDialog
    from csv_viewer.priority_dialog import PriorityDialog

    window.open_folder(folder)
    model = window.table.model()
    name_col = model.view_column(2)
    assert model.headerData(name_col, Qt.Orientation.Horizontal) == "name"  # 一覧が空なら 1 段

    window.set_column_names([("NAME", "氏名"), ("score", "点数")])
    assert model.headerData(name_col, Qt.Orientation.Horizontal) == "氏名\nname"  # 大文字小文字は無視
    assert model.headerData(model.view_column(0), Qt.Orientation.Horizontal) == "\nid"  # ない列は上段が空
    assert model.headerData(name_col, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole) == "氏名（name）"
    assert window.column_label("score") == "score（点数）"

    window.tab_bar.setCurrentIndex(1)  # 後から開いたタブにも効く
    other = window.table.model()
    assert other.headerData(other.view_column(4), Qt.Orientation.Horizontal) == "点数\nscore"

    again = MainWindow(window.settings)  # 次に起動しても覚えている
    assert again.column_names.lookup("score") == "点数"
    again.deleteLater()

    dialog = PriorityDialog(["city", "score"], ["id"], [], names=window.column_names)
    dialog.search.setText("点数")
    visible = [dialog.available.item(i).text() for i in range(2) if not dialog.available.item(i).isHidden()]
    assert visible == ["score（点数）"]
    dialog._add_selected()
    assert dialog.priority() == ["score"]  # 保存は英字の列名

    rules = ColorRulesDialog([], ["id", "score"], names=window.column_names)
    rules._add_rule()
    column_box = rules.conditions_grid.itemAtPosition(0, 0).widget()
    column_box.setEditText("score（点数）")
    assert rules.rules()[0].conditions[0].column == "score"


def test_settings_dialog_fetch_import_export(app, tmp_path, monkeypatch):
    from csv_viewer.column_names import CSourceSpec
    from csv_viewer.settings_dialog import SettingsDialog

    source = tmp_path / "wrapper.c"
    source.write_text(
        'ValueInfo OutputWrapper[] = {\n'
        '    {A, B, C, D, E, F, G, "price", "価格"},\n'
        '    {A, B, C, D, E, F, G, "qty", "数量"},\n'
        "};\n",
        encoding="utf-8",
    )
    dialog = SettingsDialog(10, 9, "", CSourceSpec(), [("price", "旧"), ("gone", "消える")])
    assert not dialog._fetch_from_c_file()  # ファイル未指定
    dialog.c_file_edit.setText(str(tmp_path / "none.c"))
    assert not dialog._fetch_from_c_file()
    assert "取得できませんでした" in dialog.status.text()
    assert dialog.names() == [("price", "旧"), ("gone", "消える")]  # 失敗したら変えない

    dialog.c_file_edit.setText(str(source))
    assert dialog._fetch_from_c_file()
    assert dialog.names() == [("price", "価格"), ("qty", "数量")]
    assert "追加 1 件、変更 1 件、削除 1 件" in dialog.status.text()

    dialog.search.setText("数")
    assert dialog.count_label.text() == "1 / 2 件"

    exported = tmp_path / "out.csv"
    assert dialog.export_to(exported)
    other = SettingsDialog(10, 9, "", CSourceSpec(), [])
    assert other.import_from(exported)
    assert other.names() == [("price", "価格"), ("qty", "数量")]
    assert other.file_folder == str(tmp_path)
    assert dialog.c_source_file() == str(source)
    dialog.font_spin.setValue(14)
    assert dialog.font_size() == 14
    dialog.column_field_spin.setValue(2)
    dialog.struct_edit.setText("")
    assert dialog.spec() == CSourceSpec("ValueInfo", "OutputWrapper", 2, 9)  # 空欄の名前は元のまま
    dialog.cache_spin.setValue(50)
    assert dialog.cache_limit_mb() == 100  # 最小は 100


def test_menus_hold_every_feature_and_toolbar_only_frequent_ones(window, folder):
    from PySide6.QtWidgets import QToolBar

    menus = {a.text(): a.menu() for a in window.menuBar().actions()}
    assert list(menus) == ["ファイル(&F)", "表示(&V)", "列(&C)", "行の色(&R)", "設定(&S)", "ヘルプ(&H)"]

    def texts(menu):
        return [a.text().split("\t")[0] for a in menu.actions() if not a.isSeparator()]

    assert texts(menus["列(&C)"]) == [
        "列の並び…", "列セットの列だけ", "列セット", "今の並びを列セットに保存…", "列セットの管理…",
    ]
    assert "色のルール…" in texts(menus["行の色(&R)"])

    toolbar = window.findChild(QToolBar)
    tool_texts = [a.text() for a in toolbar.actions() if a.text()]
    assert "列セットの管理…" not in tool_texts and "色のルール…" not in tool_texts
    assert "フォルダを開く…" in tool_texts and "列の並び…" in tool_texts

    from csv_viewer.column_sets import ColumnSet

    window.settings.set_column_sets([ColumnSet("A", ["score"]), ColumnSet("B", ["memo"])])
    window.open_folder(folder)
    window._refresh_set_combo()
    set_actions = [a for a in window.set_menu.actions() if not a.isSeparator()]
    assert [a.text() for a in set_actions] == ["優先列なし\tCtrl+0", "A\tCtrl+1", "B\tCtrl+2"]
    set_actions[2].trigger()
    assert window._priority() == ["memo"]
    checked = [a.text() for a in window.set_menu.actions() if a.isChecked()]
    assert checked == ["B\tCtrl+2"]

    window.zoom_in_action.trigger()
    assert window.font_size == window.default_font_size + 1
    window.zoom_reset_action.trigger()
    assert window.font_size == window.default_font_size
    assert "Ctrl+1〜Ctrl+9" in window.shortcuts_html()


def test_settings_dialog_spec_and_cache_limit_are_applied(window, monkeypatch, tmp_path):
    from csv_viewer import main_window as mw
    from csv_viewer.column_names import CSourceSpec

    class FakeDialog:
        file_folder = ""

        def __init__(self, **kwargs):
            assert kwargs["cache_limit_mb"] == 1000

        def exec(self):
            return True

        def font_size(self):
            return 12

        def c_source_file(self):
            return "C:/src/wrapper.c"

        def spec(self):
            return CSourceSpec("Other", "Table", 2, 3)

        def cache_limit_mb(self):
            return 2000

        def names(self):
            return [("score", "点数")]

        def file_pattern(self):
            return "OC_#.csv"

        def aux_settings(self):
            return window.settings.aux_settings()

        def pattern_settings(self):
            return window.settings.pattern_settings()

    monkeypatch.setattr(mw, "SettingsDialog", FakeDialog)
    window.open_settings()
    assert window.font_size == 12
    assert window.settings.c_source_spec() == CSourceSpec("Other", "Table", 2, 3)
    assert window.settings.cache_limit_mb == 2000
    assert window.max_cached_cells == 2000 * 1_000_000 // mw.BYTES_PER_CELL
    assert window.column_names.lookup("score") == "点数"


def test_file_pattern_change_reloads_folder(window, folder):
    (folder / "LOG_7.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    window.open_folder(folder)
    assert tab_labels(window) == ["1", "2", "10"]

    window.set_file_pattern("LOG_#.csv")
    assert window.settings.file_pattern == "LOG_#.csv"
    assert tab_labels(window) == ["7"]
    assert "LOG_数字.csv" in window.open_action.toolTip()

    window.set_file_pattern("NONE_#.csv")
    assert "NONE_数字.csv が見つかりませんでした" in window.placeholder.text()

    path = window.settings.path
    path.write_text(
        path.read_text(encoding="utf-8").replace('file_pattern = "NONE_#.csv"', 'file_pattern = "壊れた値"'),
        encoding="utf-8",
    )
    window.reload_settings_file()  # # がない値は標準に戻し、フォルダを読み直す
    assert window.settings.file_pattern == "OC_#.csv"
    assert "OC_数字.csv" in window.open_action.toolTip()


def test_settings_file_reload_and_conflict(window, folder, monkeypatch):
    window.open_folder(folder)
    path = window.settings.path
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("columns = []", 'columns = ["amount"]', 1), encoding="utf-8")
    window.reload_settings_file()  # 手で直した優先列が反映される
    assert window.settings.priority() == ["amount"]
    assert "読み直しました" in window.statusBar().currentMessage()

    # アプリを開いたまま外で直し、アプリが書こうとしたら聞く
    path.write_text(path.read_text(encoding="utf-8").replace("font_size = 0", "font_size = 15"), encoding="utf-8")
    monkeypatch.setattr(window, "_ask_settings_conflict", lambda: True)
    window.settings.on_conflict = window._ask_settings_conflict
    window.set_priority([])
    assert window.settings.priority() == ["amount"]  # 読み直したので、アプリの変更は捨てる
    assert window.settings.font_size == 15


def test_window_position_is_saved_as_numbers(app, tmp_path):
    from csv_viewer.settings import WindowGeometry

    settings = AppSettings(tmp_path / "w.toml")
    settings.window = WindowGeometry(50, 60, 700, 500, False)
    win = MainWindow(settings)
    assert (win.width(), win.height()) == (700, 500)
    win.resize(800, 600)
    win.close()
    assert AppSettings(tmp_path / "w.toml").window.width == 800
    win.deleteLater()

    settings.window = WindowGeometry(-99999, -99999, 700, 500, False)  # どの画面にも入らない
    other = MainWindow(settings)
    assert (other.width(), other.height()) == (1200, 760)
    other.deleteLater()


def test_settings_dialog_rejects_bad_file_pattern(app, monkeypatch):
    from csv_viewer import settings_dialog as sd
    from csv_viewer.column_names import CSourceSpec

    warnings = []
    monkeypatch.setattr(sd.QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog = sd.SettingsDialog(10, 9, "", CSourceSpec(), [], file_pattern="LOG_#.csv")
    assert dialog.file_pattern() == "LOG_#.csv"
    dialog.pattern_edit.setText("LOG.csv")
    assert "1 つだけ" in dialog.pattern_note.text()
    dialog.accept()
    assert warnings and dialog.result() != sd.QDialog.DialogCode.Accepted
    dialog.pattern_edit.setText("")
    assert dialog.file_pattern() == "OC_#.csv"  # 空欄は標準
