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
