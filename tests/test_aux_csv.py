"""補助 CSV の差し込み：メインの表の行の間に、補助 CSV の行をキーの順で入れる。"""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt

from conftest import flush_deleted_objects
from csv_viewer.aux_csv import AuxSettings, check_aux_file_name, load_aux, max_key, merge_order
from csv_viewer.column_sets import ColumnSet
from csv_viewer.main_window import MainWindow
from csv_viewer.settings import AppSettings
from csv_viewer.table_data import TableData
from csv_viewer.table_model import CHANGED_ROLE, CsvTableModel, build_aux_view

MAIN = "time,no,label,speed,mode\n09:00,1,a,10,ON\n09:02,2,b,12,ON\n09:05,3,c,12,OFF\n"
AUX = "time,event,level\n09:03,警報A,2\n09:01,操作B,1\n09:05,同時刻,3\n"


# ---- 差し込みの順 ----


def test_merge_order_inserts_by_key_without_reordering_main():
    assert merge_order(["09:00", "09:02", "09:05"], ["09:03", "09:01", "09:05"]) == [
        0, ~1, 1, ~0, 2, ~2,  # 同じキーは補助の行がメインの後ろ
    ]
    assert merge_order(["1", "2", "10"], ["9", "10"]) == [0, 1, ~0, 2, ~1]  # 数値の順


def test_merge_order_takes_rows_after_previous_file_up_to_this_file():
    aux = ["0", "", "5", "11", "1", "10"]
    # 前のファイルのいちばん大きいキーが 0：0 以下は前のファイルの分、11 は次のファイルの分、空欄は差し込まない
    assert merge_order(["1", "2", "10"], aux, after="0") == [0, ~4, 1, ~2, 2, ~5]
    # 前のファイルが -5 なら、すき間の 0 はこのファイルの先頭に入る
    assert merge_order(["1", "2", "10"], aux, after="-5") == [~0, 0, ~4, 1, ~2, 2, ~5]
    # 最初のファイル（after なし）は下の端なし、最後のファイル（to_end）は上の端なし
    assert merge_order(["1", "2", "10"], aux) == [~0, 0, ~4, 1, ~2, 2, ~5]
    assert merge_order(["1", "2", "10"], aux, after="1", to_end=True) == [0, 1, ~2, 2, ~5, ~3]
    assert merge_order([], ["x"]) == []
    assert merge_order(["", "3"], ["3", "2"], after="2") == [0, 1, ~0]  # 空欄のメインのキーは使わない


def test_max_key():
    assert max_key(["9", "10", ""]) == "10"  # 数値の順
    assert max_key(["09:05", "09:10"]) == "09:10"
    assert max_key(["", " "]) is None


def test_merge_order_keeps_aux_order_for_equal_keys_and_unsorted_main():
    assert merge_order(["1", "5"], ["5", "5", "1"]) == [0, ~2, 1, ~0, ~1]
    # メインが途中で順になっていなくても並べ替えない（大きいキーの手前に入る）
    assert merge_order(["1", "9", "3", "10"], ["4"]) == [0, ~0, 1, 2, 3]


# ---- 補助 CSV の読み込み ----


def test_check_aux_file_name():
    assert check_aux_file_name("") is None
    assert check_aux_file_name("event.csv") is None
    assert check_aux_file_name("event_#.csv") is None
    assert "使えない文字" in check_aux_file_name("sub/event.csv")
    assert "1 つだけ" in check_aux_file_name("e_#_#.csv")


def test_load_single_and_numbered_files(tmp_path: Path):
    (tmp_path / "Event.CSV").write_text(AUX, encoding="utf-8")
    aux = load_aux(tmp_path, "event.csv")  # 大文字小文字は区別しない
    assert aux.columns == ["time", "event", "level"] and aux.row_count == 3
    assert load_aux(tmp_path, "none.csv") is None

    (tmp_path / "ev_2.csv").write_text("time,event\n09:10,b1\n", encoding="utf-8")
    (tmp_path / "ev_1.csv").write_text("time,event\n09:00,a1\n09:01,a2\n", encoding="utf-8")
    (tmp_path / "ev_10.csv").write_text("time,note,event\n09:20,メモ,c1\n", encoding="cp932")
    aux = load_aux(tmp_path, "ev_#.csv")
    assert aux.files == ["ev_1.csv", "ev_2.csv", "ev_10.csv"]
    assert aux.columns == ["time", "event", "note"]  # 列名を合わせてつなげる
    assert aux.rows == [
        ["09:00", "a1", ""], ["09:01", "a2", ""], ["09:10", "b1", ""], ["09:20", "c1", "メモ"],
    ]
    assert aux.origins[2] == ("ev_2.csv", 1)
    assert any("列名が違う" in w for w in aux.warnings)


# ---- モデル ----


def make_model(tmp_path: Path, settings=AuxSettings(file_name="aux.csv")) -> CsvTableModel:
    (tmp_path / "aux.csv").write_text(AUX, encoding="utf-8")
    rows = [line.split(",") for line in MAIN.strip().split("\n")]
    data = TableData(rows, 5)
    model = CsvTableModel(data, [])
    model.set_aux(build_aux_view(data, load_aux(tmp_path, "aux.csv"), settings))
    return model


def labels(model):
    return [model.headerData(r, Qt.Orientation.Vertical) for r in range(model.rowCount())]


def test_model_rows_columns_and_absent_cells(app, tmp_path):
    model = make_model(tmp_path)
    assert labels(model) == ["1", "補2", "2", "補1", "3", "補3"]
    names = [model.column_name(c) for c in range(model.columnCount())]
    assert names == ["time", "no", "label", "event", "level", "speed", "mode"]  # 補助の列は固定列の右
    assert model.is_aux_column(3) and not model.is_aux_column(5)

    assert model.cell_text(1, 0) == "09:01"  # 補助の行のキーはメインのキー列に
    assert model.cell_text(1, 3) == "操作B"
    assert model.cell_text(1, 5) == "" and model.is_absent(1, 5)
    assert model.cell_text(0, 3) == "" and model.is_absent(0, 3)
    assert not model.is_absent(1, 0) and not model.is_absent(0, 5)
    assert model.visible_row_count == 3 and model.aux_row_count == 3

    absent = model.index(1, 5).data(Qt.ItemDataRole.BackgroundRole).color().name()
    aux_row = model.index(1, 3).data(Qt.ItemDataRole.BackgroundRole).color().name()
    assert absent != aux_row
    assert model.index(0, 5).data(Qt.ItemDataRole.BackgroundRole) is None  # メインの行はそのまま
    tip = model.headerData(1, Qt.Orientation.Vertical, Qt.ItemDataRole.ToolTipRole)
    assert "aux.csv の 2 件目" in tip


def test_model_settings_prefix_hidden_and_keys(app, tmp_path):
    settings = AuxSettings(
        file_name="aux.csv", header_prefix="[補助] ", row_prefix="E", hidden_columns=("level",)
    )
    model = make_model(tmp_path, settings)
    assert model.header_text(3) == "[補助] event"
    assert model.column_name(4) == "speed"  # level は表示しない
    assert labels(model)[1] == "E2"

    bad = make_model(tmp_path, AuxSettings(file_name="aux.csv", main_key="missing"))
    assert bad.aux.problem == "キー列 missing がありません"
    assert bad.rowCount() == 3 and bad.columnCount() == 5  # 差し込まない
    bad = make_model(tmp_path, AuxSettings(file_name="aux.csv", aux_key="nope"))
    assert "補助 CSV にキー列 nope" in bad.aux.problem


def test_model_filters_with_aux_rows(app, tmp_path):
    model = make_model(tmp_path)
    model.set_view("EVENT", None)  # 列名フィルタは補助の列名にもかかる。行は減らさない
    assert [model.column_name(c) for c in range(model.columnCount())] == [
        "time", "no", "label", "event",
    ]
    assert labels(model) == ["1", "補2", "2", "補1", "3", "補3"]
    model.set_view("", frozenset())  # 変化フィルタ: 補助の行はいつも残す
    assert labels(model) == ["1", "補2", "2", "補1", "3", "補3"]
    model.set_view("", frozenset({"speed"}))  # mode だけ比べる → 3 行目だけ変化
    assert labels(model) == ["1", "補2", "補1", "3", "補3"]
    row = labels(model).index("3")
    assert model.index(row, model.view_column(4)).data(CHANGED_ROLE)
    assert not model.index(1, 3).data(CHANGED_ROLE)  # 補助の行は目立たせない
    model.set_aux(None)
    assert labels(model) == ["1", "3"]


def test_model_only_priority_keeps_aux_columns(app, tmp_path):
    model = make_model(tmp_path)
    model.set_priority(["mode"], only_priority=True)
    names = [model.column_name(c) for c in range(model.columnCount())]
    assert names == ["time", "no", "label", "event", "level", "mode"]


# ---- 設定 ----


def test_aux_settings_round_trip(tmp_path: Path):
    path = tmp_path / "c.ini"
    s = AppSettings(QSettings(str(path), QSettings.Format.IniFormat))
    assert s.aux_settings() == AuxSettings()
    value = AuxSettings("ev_#.csv", "time", "時刻", "[補助] ", "E", ("level", "メモ"))
    s.set_aux_settings(value)
    s.sync()
    assert AppSettings(QSettings(str(path), QSettings.Format.IniFormat)).aux_settings() == value


def test_settings_dialog_aux_tab(app, monkeypatch):
    from csv_viewer import settings_dialog as sd
    from csv_viewer.column_names import CSourceSpec

    dialog = sd.SettingsDialog(
        10, 9, "", CSourceSpec(), [],
        aux_settings=AuxSettings("aux.csv", hidden_columns=("level", "gone")),
        aux_columns=["time", "event", "level"],
        main_columns=["time", "no", "label"],
    )
    items = [dialog.aux_columns_list.item(i) for i in range(dialog.aux_columns_list.count())]
    assert [i.text() for i in items] == ["time", "event", "level", "gone（補助 CSV にない列）"]
    assert [i.checkState() == Qt.CheckState.Checked for i in items] == [True, True, False, False]
    items[1].setCheckState(Qt.CheckState.Unchecked)
    dialog.hide_edit.setText("extra")
    dialog._add_hidden_column()
    dialog.aux_key_combo.setCurrentText("time")
    dialog.header_prefix_edit.setText("[補] ")
    result = dialog.aux_settings()
    assert result.hidden_columns == ("event", "level", "gone", "extra")
    assert result.aux_key == "time" and result.header_prefix == "[補] "

    warnings = []
    monkeypatch.setattr(sd.QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog.aux_file_edit.setText("a/b.csv")
    assert "使えない文字" in dialog.aux_file_note.text()
    dialog.accept()
    assert warnings and dialog.result() != sd.QDialog.DialogCode.Accepted


# ---- メインウィンドウ ----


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
    (data / "OC_1.csv").write_text(MAIN, encoding="utf-8")
    (data / "OC_2.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (data / "event.csv").write_text(AUX, encoding="utf-8")
    return data


def window_labels(window):
    model = window.table.model()
    return [model.row_label(r) for r in range(model.rowCount())]


def test_window_puts_gap_rows_at_head_of_next_tab(window, tmp_path: Path):
    data = tmp_path / "gap"
    data.mkdir()
    (data / "OC_1.csv").write_text("time,v\n09:00,a\n09:05,b\n", encoding="utf-8")
    (data / "OC_2.csv").write_text("time,v\n09:10,c\n09:20,d\n", encoding="utf-8")
    (data / "OC_3.csv").write_text("time,v\n09:30,e\n", encoding="utf-8")
    (data / "event.csv").write_text(
        "time,event\n08:50,前\n09:03,1\n09:05,1末\n09:07,すき間\n09:15,2\n09:25,すき間2\n09:40,後\n",
        encoding="utf-8",
    )
    window.open_folder(data)
    window.set_aux_settings(AuxSettings(file_name="event.csv"))
    window.set_aux_insert(True)
    # 最初のタブは 09:05 まで（それより前の行も先頭に入る）
    assert window_labels(window) == ["補1", "1", "補2", "2", "補3"]
    window.tab_bar.setCurrentIndex(2)  # 先に後ろのタブを開いても、前のタブのキーを読んで決める
    assert window_labels(window) == ["補6", "1", "補7"]  # すき間の 09:25 は先頭、最後のタブは後ろも
    window.tab_bar.setCurrentIndex(1)
    assert window_labels(window) == ["補4", "1", "補5", "2"]  # すき間の 09:07 は先頭、09:25 は次のタブ


def test_window_toggle_status_and_reload(window, folder):
    window.open_folder(folder)
    assert not window.aux_action.isEnabled()  # ファイル名を決めるまで押せない
    window.set_aux_insert(True)
    assert not window.aux_on

    window.set_aux_settings(AuxSettings(file_name="event.csv"))
    assert window.aux_action.isEnabled() and not window.aux_action.isChecked()
    window.aux_action.trigger()  # Ctrl+R と同じ
    assert window.aux_on
    assert window_labels(window) == ["1", "補2", "2", "補1", "3", "補3"]
    assert "補助 3 行を差し込み（キー: time ← time）" in window.status_label.text()

    window.tab_bar.setCurrentIndex(1)  # キー列名が空欄なので、このタブでは 1 列目 x で比べる
    # 補助の行は前のタブのいちばん大きいキー（09:05）以下なので、このタブには差し込まない
    assert window_labels(window) == ["1"]
    assert "補助 0 行を差し込み" in window.status_label.text()
    window.tab_bar.setCurrentIndex(0)

    (folder / "event.csv").write_text("time,event\n09:04,追加\n", encoding="utf-8")
    window.reload()  # F5 で補助 CSV も読み直す
    assert window_labels(window) == ["1", "2", "補1", "3"]

    (folder / "event.csv").unlink()
    window.reload()
    assert window_labels(window) == ["1", "2", "3"]
    assert "差し込みなし: event.csv が見つかりません" in window.status_label.text()

    window.set_aux_settings(AuxSettings())  # ファイル名を消すとオフ
    assert not window.aux_on and not window.aux_action.isEnabled()


def test_window_missing_key_message(window, folder):
    window.set_aux_settings(AuxSettings(file_name="event.csv", main_key="time"))
    window.open_folder(folder)
    window.set_aux_insert(True)
    window.tab_bar.setCurrentIndex(1)
    assert "差し込みなし: キー列 time がありません" in window.status_label.text()


def test_window_change_filter_and_colors_with_aux(window, folder):
    window.set_aux_settings(AuxSettings(file_name="event.csv"))
    window.settings.set_exclude_sets([ColumnSet("速度", ["speed"])])
    window.set_active_exclude_set("速度")
    window.open_folder(folder)
    window.set_aux_insert(True)
    window.set_change_filter(True)
    assert window_labels(window) == ["1", "補2", "補1", "3", "補3"]
    assert "変化あり 2 / 3 行" in window.status_label.text()

    window.color_rows([0, 1], "#ff0000")  # 補助の行（補2）には塗らない
    assert window._current.manual_colors == {0: "#ff0000"}

    from PySide6.QtWidgets import QMenu

    menu = QMenu()
    window._add_row_color_actions(menu, [1])
    assert menu.actions()[0].text() == "補助 CSV の行には色をつけられません"


def test_key_name_falls_back_to_other_side_exactly(app, tmp_path):
    # 補助のキー列は 2 列目
    (tmp_path / "aux.csv").write_text("event,time, TIME \n操作B,09:01,x\n警報A,09:03,y\n", encoding="utf-8")
    rows = [line.split(",") for line in MAIN.strip().split("\n")]
    data = TableData(rows, 5)
    aux = load_aux(tmp_path, "aux.csv")

    view = build_aux_view(data, aux, AuxSettings(file_name="aux.csv", main_key="time"))
    assert (view.main_key, view.aux_key, view.problem) == (0, 1, "")  # 補助は空欄 → メインと同じ名前
    view = build_aux_view(data, aux, AuxSettings(file_name="aux.csv", aux_key="time"))
    assert (view.main_key, view.aux_key, view.problem) == (0, 1, "")  # メインは空欄 → 補助と同じ名前
    view = build_aux_view(data, aux, AuxSettings(file_name="aux.csv", main_key="label"))
    assert (view.main_key, view.aux_key) == (2, 0)  # 補助に同じ名前がなければ 1 列目
    view = build_aux_view(data, aux, AuxSettings(file_name="aux.csv"))
    assert (view.main_key, view.aux_key) == (0, 0)  # 両方空欄なら両方 1 列目
    # 名前が違っても指定すればキーにできる（" TIME " はメインの time と同じ列として扱う）
    view = build_aux_view(data, aux, AuxSettings(file_name="aux.csv", main_key="time", aux_key=" TIME "))
    assert (view.main_key, view.aux_key, view.problem) == (0, 2, "")
    view = build_aux_view(data, aux, AuxSettings(file_name="aux.csv", main_key="time", aux_key="TIME"))
    assert view.problem == "補助 CSV にキー列 TIME がありません"  # 大文字小文字・空白は区別する


def test_show_column_name_quotes_spaces():
    from csv_viewer.table_model import show_column_name

    assert show_column_name("date") == "date"
    assert show_column_name(" date") == '" date"'
