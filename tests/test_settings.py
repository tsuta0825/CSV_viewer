import tomllib
from pathlib import Path

from PySide6.QtCore import QSettings

from csv_viewer import settings as settings_module
from csv_viewer.aux_csv import AuxSettings
from csv_viewer.coloring import ColorRule, Condition
from csv_viewer.column_names import CSourceSpec
from csv_viewer.column_sets import ColumnSet, sets_from_json
from csv_viewer.settings import AppSettings, WindowGeometry, default_settings_path


def test_default_path_is_toml_next_to_project():
    path = default_settings_path()
    assert path.name == "csv_viewer.toml"
    assert path.parent == Path(settings_module.__file__).resolve().parents[2]


def test_default_path_next_to_frozen_exe(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(settings_module.sys, "executable", str(tmp_path / "csv_viewer.exe"))
    assert default_settings_path() == tmp_path / "csv_viewer.toml"


def test_new_file_has_every_item_with_comments(tmp_path: Path):
    path = tmp_path / "csv_viewer.toml"
    AppSettings(path)
    text = path.read_text(encoding="utf-8")
    data = tomllib.loads(text)
    assert set(data) == {"display", "files", "priority", "exclude", "aux", "test_pattern", "c_source", "window", "state"}
    assert data["c_source"]["struct_type"] == "ValueInfo" and data["c_source"]["column_field"] == 8
    assert data["files"]["file_pattern"] == "OC_#.csv"
    assert "# 表の文字サイズ" in text and "  between: " in text  # 説明と test の一覧


def test_values_round_trip_through_toml_file(tmp_path: Path):
    path = tmp_path / "csv_viewer.toml"
    s = AppSettings(path)
    s.last_folder = r"C:\データ\フォルダ"
    s.set_priority(["金額", ' 引用"符'])
    s.set_column_sets([ColumnSet("請求", ["金額", "請求日"]), ColumnSet("空", [])])
    s.set_exclude_sets([ColumnSet("毎回", ["tick"])])
    s.active_exclude_set = "毎回"
    rules = [ColorRule("警報", "#ffcc00", [Condition("mode", "equals", "ALARM"), Condition("v", "between", "1", "5")])]
    s.set_color_rules(rules)
    s.set_aux_settings(AuxSettings("ev_#.csv", "date", " date", "[補] ", "E", ("level",)))
    s.set_c_source_spec(CSourceSpec("Other", "Table", 2, 3))
    s.c_source_file = "C:/src/a.c"
    s.font_size = 12
    s.cache_limit_mb = 2000
    s.file_pattern = "LOG_#.csv"
    s.window = WindowGeometry(-8, 20, 900, 700, True)

    again = AppSettings(path)
    assert again.last_folder == r"C:\データ\フォルダ"
    assert again.priority() == ["金額", ' 引用"符']
    assert again.column_sets() == [ColumnSet("請求", ["金額", "請求日"]), ColumnSet("空", [])]
    assert again.exclude_sets() == [ColumnSet("毎回", ["tick"])]
    assert again.active_exclude_set == "毎回"
    assert again.color_rules() == rules
    assert again.aux_settings() == AuxSettings("ev_#.csv", "date", " date", "[補] ", "E", ("level",))
    assert again.c_source_spec() == CSourceSpec("Other", "Table", 2, 3)
    assert again.c_source_file == "C:/src/a.c"
    assert (again.font_size, again.cache_limit_mb, again.file_pattern) == (12, 2000, "LOG_#.csv")
    assert again.window == WindowGeometry(-8, 20, 900, 700, True)

    text = path.read_text(encoding="utf-8")
    assert "[[column_sets]]" in text and "[[exclude.sets]]" in text
    assert "[[color_rules.conditions]]" in text and 'test = "between"' in text


def test_hand_edited_file_is_read(tmp_path: Path):
    path = tmp_path / "csv_viewer.toml"
    path.write_text(
        """
[display]
font_size = 14
[priority]
columns = ["a", "b"]
[[column_sets]]
name = "セット"
columns = ["x"]
[[color_rules]]
name = "r"
color = "#ff0000"
  [[color_rules.conditions]]
  column = "mode"
  test = "equals"
  value = "ON"
[c_source]
column_field = "abc"
""",
        encoding="utf-8",
    )
    s = AppSettings(path)
    assert s.font_size == 14 and s.priority() == ["a", "b"]
    assert s.column_sets() == [ColumnSet("セット", ["x"])]
    assert s.color_rules() == [ColorRule("r", "#ff0000", [Condition("mode", "equals", "ON")])]
    assert s.c_source_spec().column_field == 8  # 数でなければ標準の値
    assert not s.problem


def test_column_names_are_kept_in_separate_csv(tmp_path: Path):
    path = tmp_path / "csv_viewer.toml"
    s = AppSettings(path)
    s.set_column_names([("price", "価格"), ("a,b", '引用符"')])
    names_file = tmp_path / "csv_viewer_names.csv"
    assert names_file.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM 付き UTF-8
    assert "price" not in path.read_text(encoding="utf-8")
    assert AppSettings(path).column_names() == [("price", "価格"), ("a,b", '引用符"')]


def test_broken_file_is_set_aside(tmp_path: Path):
    path = tmp_path / "csv_viewer.toml"
    path.write_text("[display]\nfont_size = = 3\n", encoding="utf-8")
    s = AppSettings(path)
    assert "読めませんでした" in s.problem and "line 2" in s.problem
    assert (tmp_path / "csv_viewer.toml.broken").read_text(encoding="utf-8").startswith("[display]")
    assert s.font_size is None
    assert tomllib.loads(path.read_text(encoding="utf-8"))  # 標準の設定で作り直す


def test_old_ini_is_migrated_once(tmp_path: Path):
    old = tmp_path / "csv_viewer.ini"
    qs = QSettings(str(old), QSettings.Format.IniFormat)
    qs.setValue("priority_header", '["金額"]')  # ずっと前の保存名
    qs.setValue("column_sets", '[{"name": "請求", "columns": ["金額"]}]')
    qs.setValue("column_names", '[["price", "価格"]]')
    qs.setValue("aux_key", " date")
    qs.setValue("font_size", 13)
    qs.sync()
    del qs

    s = AppSettings(tmp_path / "csv_viewer.toml")
    assert s.priority() == ["金額"]
    assert s.column_sets() == [ColumnSet("請求", ["金額"])]
    assert s.column_names() == [("price", "価格")]
    assert s.aux_settings().aux_key == " date"
    assert s.font_size == 13
    assert not old.exists() and (tmp_path / "csv_viewer.ini.old").exists()
    assert (tmp_path / "csv_viewer_names.csv").exists()


def test_outside_change_asks_before_writing(tmp_path: Path):
    path = tmp_path / "csv_viewer.toml"
    s = AppSettings(path)
    s.font_size = 10
    path.write_text(path.read_text(encoding="utf-8").replace("font_size = 10", "font_size = 20"), encoding="utf-8")

    asked, reloaded = [], []
    s.on_conflict = lambda: asked.append(1) or True  # 読み直す
    s.on_reloaded = lambda: reloaded.append(1)
    s.set_priority(["x"])
    assert asked and reloaded
    assert s.font_size == 20 and s.priority() == []  # 手で直した内容を使い、アプリの変更は捨てる

    path.write_text(path.read_text(encoding="utf-8").replace("font_size = 20", "font_size = 21"), encoding="utf-8")
    s.on_conflict = lambda: False  # 上書きする
    s.set_priority(["y"])
    again = AppSettings(path)
    assert again.priority() == ["y"] and again.font_size == 20

    asked.clear()
    s.on_conflict = lambda: asked.append(1) or True
    s.set_priority(["z"])  # 外で変わっていなければ聞かない
    assert not asked


def test_broken_column_sets_are_skipped():
    assert sets_from_json("not json") == []
    assert sets_from_json('[{"name": "", "columns": []}, 3, {"name": "a", "columns": ["x"]}]') == [
        ColumnSet("a", ["x"])
    ]
