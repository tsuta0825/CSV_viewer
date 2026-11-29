"""アプリの設定（前回のフォルダ、ウィンドウ、ヘッダー、優先列）の保存と読み込み。

レジストリは使わず、INI ファイル（csv_viewer.ini）に保存する。置き場所は exe と同じフォルダ
（開発中はプロジェクトのフォルダ）。そこに書き込めないときは %APPDATA%\\csv_viewer\\ に置く。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings

from .coloring import ColorRule, rules_from_json, rules_to_json
from .column_sets import ColumnSet, sets_from_json, sets_to_json

ORGANIZATION = "csv_viewer"
APPLICATION = "csv_viewer"
SETTINGS_FILE_NAME = "csv_viewer.ini"
DEFAULT_CACHE_LIMIT_MB = 1000
MIN_CACHE_LIMIT_MB = 100


def _is_writable_dir(folder: Path) -> bool:
    probe = folder / ".csv_viewer_write_test"
    try:
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def default_settings_path() -> Path:
    if getattr(sys, "frozen", False):  # PyInstaller で作った exe
        base = Path(sys.executable).resolve().parent
    else:  # src/csv_viewer/settings.py → プロジェクトのフォルダ
        base = Path(__file__).resolve().parents[2]
    path = base / SETTINGS_FILE_NAME
    if (path.exists() and os.access(path, os.W_OK)) or (
        not path.exists() and _is_writable_dir(base)
    ):
        return path
    fallback = Path(os.environ.get("APPDATA") or Path.home()) / APPLICATION
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback / SETTINGS_FILE_NAME


class AppSettings:
    def __init__(self, settings: QSettings | None = None):
        self._s = settings or QSettings(str(default_settings_path()), QSettings.Format.IniFormat)

    # QSettings はリストや真偽値の戻り値の型が環境で揺れるため、文字列で保存する。

    @property
    def last_folder(self) -> str:
        return str(self._s.value("last_folder", "") or "")

    @last_folder.setter
    def last_folder(self, value: str) -> None:
        self._s.setValue("last_folder", value)

    def priority(self) -> list[str]:
        # "priority_header" は、ヘッダーの切り替えがあった頃の保存名。
        raw = self._s.value("priority", self._s.value("priority_header", "[]"))
        try:
            value = json.loads(str(raw))
        except json.JSONDecodeError:
            return []
        return [str(name) for name in value] if isinstance(value, list) else []

    def set_priority(self, names: list[str]) -> None:
        self._s.setValue("priority", json.dumps(names, ensure_ascii=False))

    @property
    def cache_limit_mb(self) -> int:
        """読み込んだ CSV をメモリに残しておく上限（MB の目安）。ini の cache_limit_mb で変えられる。"""
        try:
            value = int(str(self._s.value("cache_limit_mb", DEFAULT_CACHE_LIMIT_MB)))
        except ValueError:
            return DEFAULT_CACHE_LIMIT_MB
        return max(MIN_CACHE_LIMIT_MB, value)

    def color_rules(self) -> list[ColorRule]:
        return rules_from_json(str(self._s.value("color_rules", "[]")))

    def set_color_rules(self, rules: list[ColorRule]) -> None:
        self._s.setValue("color_rules", rules_to_json(rules))

    def column_sets(self) -> list[ColumnSet]:
        return sets_from_json(str(self._s.value("column_sets", "[]")))

    def set_column_sets(self, sets: list[ColumnSet]) -> None:
        self._s.setValue("column_sets", sets_to_json(sets))

    @property
    def geometry(self) -> QByteArray | None:
        value = self._s.value("window_geometry")
        return value if isinstance(value, QByteArray) else None

    @geometry.setter
    def geometry(self, value: QByteArray) -> None:
        self._s.setValue("window_geometry", value)

    def sync(self) -> None:
        self._s.sync()
