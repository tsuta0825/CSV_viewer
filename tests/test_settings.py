from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings

from csv_viewer import settings as settings_module
from csv_viewer.column_sets import ColumnSet, sets_from_json
from csv_viewer.settings import AppSettings, default_settings_path


def test_default_path_is_ini_next_to_project():
    path = default_settings_path()
    assert path.name == "csv_viewer.ini"
    assert path.parent == Path(settings_module.__file__).resolve().parents[2]


def test_default_path_next_to_frozen_exe(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(settings_module.sys, "executable", str(tmp_path / "csv_viewer.exe"))
    assert default_settings_path() == tmp_path / "csv_viewer.ini"


def test_values_round_trip_through_ini_file(tmp_path: Path):
    path = tmp_path / "csv_viewer.ini"
    s = AppSettings(QSettings(str(path), QSettings.Format.IniFormat))
    s.last_folder = r"C:\データ\フォルダ"
    s.set_priority(["金額"])
    s.set_column_sets([ColumnSet("請求", ["金額", "請求日"]), ColumnSet("空", [])])
    s.geometry = QByteArray(b"\x01\x02geometry")
    s.sync()

    assert path.exists()
    again = AppSettings(QSettings(str(path), QSettings.Format.IniFormat))
    assert again.last_folder == r"C:\データ\フォルダ"
    assert again.priority() == ["金額"]
    assert again.column_sets() == [ColumnSet("請求", ["金額", "請求日"]), ColumnSet("空", [])]
    assert again.geometry == QByteArray(b"\x01\x02geometry")


def test_old_priority_key_is_still_read(tmp_path: Path):
    qs = QSettings(str(tmp_path / "old.ini"), QSettings.Format.IniFormat)
    qs.setValue("priority_header", '["金額"]')
    assert AppSettings(qs).priority() == ["金額"]


def test_broken_column_sets_are_skipped():
    assert sets_from_json("not json") == []
    assert sets_from_json('[{"name": "", "columns": []}, 3, {"name": "a", "columns": ["x"]}]') == [
        ColumnSet("a", ["x"])
    ]


def test_annotate_writes_defaults_and_comments_and_values_survive(tmp_path: Path):
    from csv_viewer.settings import KEY_COMMENTS

    path = tmp_path / "csv_viewer.ini"
    s = AppSettings(QSettings(str(path), QSettings.Format.IniFormat))
    s.set_column_names([("price", "価格"), ("a,b", '引用符"')])
    s.font_size = 12
    s.geometry = QByteArray(b"\x01geo")
    s.annotate()
    s.annotate()  # 何度書いても説明は重ならない

    text = path.read_text(encoding="utf-8")
    assert text.count("; 配列の各要素 { ... } の何番目（1 始まり）に CSV の列名") == 1
    assert "c_struct_type=ValueInfo" in text and "c_column_name_field=8" in text
    for key in KEY_COMMENTS:
        assert f"{key}=" in text, key  # すべての項目に値と説明がある

    again = AppSettings(QSettings(str(path), QSettings.Format.IniFormat))
    assert again.column_names() == [("price", "価格"), ("a,b", '引用符"')]
    assert again.font_size == 12
    assert again.geometry == QByteArray(b"\x01geo")
    spec = again.c_source_spec()
    assert (spec.struct_type, spec.array_name, spec.column_field, spec.japanese_field) == (
        "ValueInfo",
        "OutputWrapper",
        8,
        9,
    )


def test_c_source_spec_can_be_changed_in_ini(tmp_path: Path):
    path = tmp_path / "csv_viewer.ini"
    path.write_text(
        "[General]\nc_struct_type=Other\nc_array_name=Table\nc_column_name_field=2\n"
        "c_japanese_name_field=abc\n",
        encoding="utf-8",
    )
    spec = AppSettings(QSettings(str(path), QSettings.Format.IniFormat)).c_source_spec()
    assert (spec.struct_type, spec.array_name, spec.column_field, spec.japanese_field) == (
        "Other",
        "Table",
        2,
        9,  # 数でなければ標準の値
    )
