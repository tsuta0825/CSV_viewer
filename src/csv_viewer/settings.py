"""アプリの設定の保存と読み込み。

レジストリは使わず、INI ファイル（csv_viewer.ini）に保存する。置き場所は exe と同じフォルダ
（開発中はプロジェクトのフォルダ）。そこに書き込めないときは %APPDATA%\\csv_viewer\\ に置く。

Qt の QSettings は INI を書き直すたびにコメントを消すので、終了時と設定画面を閉じたときに
annotate() で各項目の上に説明（; で始まる行。読むときは無視される）を書き足す。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings

from .aux_csv import DEFAULT_ROW_PREFIX, AuxSettings, check_aux_file_name
from .coloring import ColorRule, rules_from_json, rules_to_json
from .column_names import (
    DEFAULT_ARRAY_NAME,
    DEFAULT_COLUMN_FIELD,
    DEFAULT_JAPANESE_FIELD,
    DEFAULT_STRUCT_TYPE,
    CSourceSpec,
    names_from_json,
    names_to_json,
)
from .column_sets import ColumnSet, sets_from_json, sets_to_json
from .loader import DEFAULT_FILE_PATTERN, check_file_pattern

ORGANIZATION = "csv_viewer"
APPLICATION = "csv_viewer"
SETTINGS_FILE_NAME = "csv_viewer.ini"
DEFAULT_CACHE_LIMIT_MB = 1000
MIN_CACHE_LIMIT_MB = 100
MIN_FONT_SIZE = 6
MAX_FONT_SIZE = 32

# INI に書き足す説明。キー → 説明の行。並びは INI の中の並びと関係ない。
KEY_COMMENTS: dict[str, list[str]] = {
    "c_struct_type": [
        "日本語名を読む C のソースで、構造体の型名。設定画面（設定 → 設定… → 日本語名）でも変えられる。",
        f"「型名 配列名[] = {{ ... }};」の型名の部分。標準は {DEFAULT_STRUCT_TYPE}",
    ],
    "c_array_name": [
        "日本語名を読む C のソースで、配列の名前。標準は " + DEFAULT_ARRAY_NAME,
    ],
    "c_column_name_field": [
        "配列の各要素 { ... } の何番目（1 始まり）に CSV の列名が入っているか。標準は "
        f"{DEFAULT_COLUMN_FIELD}",
    ],
    "c_japanese_name_field": [
        "配列の各要素 { ... } の何番目（1 始まり）に日本語名が入っているか。標準は "
        f"{DEFAULT_JAPANESE_FIELD}",
    ],
    "c_source_file": [
        "日本語名を読む C のソースファイルの場所。設定画面（設定 → 設定… → 日本語名）で選ぶ。",
    ],
    "column_names": [
        "覚えている列名と日本語名の一覧（[[列名, 日本語名], ...] の JSON）。",
        "設定画面の「C ファイルから取得」や「インポート…」で入れ替わる。手で直すより CSV で取り込む方が安全。",
    ],
    "font_size": [
        f"表の文字サイズ（pt、{MIN_FONT_SIZE}〜{MAX_FONT_SIZE}）。空欄なら Windows の標準のサイズ。",
    ],
    "file_pattern": [
        "読み込むファイル名の形。# が番号の部分（例: OC_#.csv、LOG_#.csv、OC_#_result.csv）。",
        f"大文字小文字は区別しない。標準は {DEFAULT_FILE_PATTERN}。設定画面（設定 → 設定… → その他）でも変えられる。",
    ],
    "aux_file_name": [
        "差し込む補助 CSV のファイル名（開いたフォルダの直下から読む）。空欄なら差し込みを使わない。",
        "# を入れると（例: event_#.csv）、当てはまるファイルを番号の順につなげて 1 つの補助 CSV にする。",
    ],
    "aux_main_key": ["補助 CSV を差し込むときの、メインの CSV のキー列の列名。空欄なら aux_key と同じ名前の列（なければ 1 列目）。完全一致（大文字小文字・前後の空白も区別する）。"],
    "aux_key": ["補助 CSV のキー列の列名。空欄なら aux_main_key と同じ名前の列（なければ 1 列目）。完全一致（大文字小文字・前後の空白も区別する）。"],
    "aux_header_prefix": ["補助の列の見出しの頭に付ける文字（例: [補助] ）。空欄なら列名そのまま。"],
    "aux_row_prefix": [f"補助の行の行番号の頭に付ける文字。標準は {DEFAULT_ROW_PREFIX}"],
    "aux_hidden_columns": ["表示しない補助の列の列名（JSON 配列）。"],
    "cache_limit_mb": [
        "読み込んだ CSV をメモリに残しておく上限（MB の目安）。超えたら長く見ていないタブから捨てる。",
        f"標準は {DEFAULT_CACHE_LIMIT_MB}、最小 {MIN_CACHE_LIMIT_MB}。設定画面（設定 → 設定… → その他）でも変えられる。",
    ],
    "last_folder": ["前回開いたフォルダ（「フォルダを開く…」の最初の場所に使うだけ。自動では読まない）。"],
    "sets_file_folder": ["列セットや日本語名をインポート／エクスポートしたときのフォルダ。"],
    "priority": ["今の優先列（固定列のすぐ右に並べる列名の JSON 配列）。"],
    "column_sets": ["列セット（名前を付けた優先列の並び）の一覧。「列セット」の「管理…」で編集する。"],
    "color_rules": ["行の色のルールの一覧。「色のルール…」で編集する。"],
    "exclude_sets": [
        "変化フィルタの除外リスト（名前と、変化を比べない列名の一覧）。「変化フィルタの設定…」で編集する。",
    ],
    "active_exclude_set": [
        "変化フィルタで使う除外リストの名前。空欄なら「除外なし」（固定列のほかは全列を比べる）。",
    ],
    "window_geometry": ["ウィンドウの大きさと位置（アプリが書く値。消すと初期の大きさに戻る）。"],
}

# 値がなくても標準の値で書き出しておく項目（INI を開けば変えられる項目が分かるように）。
DEFAULT_VALUES: dict[str, object] = {
    "c_struct_type": DEFAULT_STRUCT_TYPE,
    "c_array_name": DEFAULT_ARRAY_NAME,
    "c_column_name_field": DEFAULT_COLUMN_FIELD,
    "c_japanese_name_field": DEFAULT_JAPANESE_FIELD,
    "c_source_file": "",
    "column_names": "[]",
    "font_size": "",
    "cache_limit_mb": DEFAULT_CACHE_LIMIT_MB,
    "file_pattern": DEFAULT_FILE_PATTERN,
    "aux_file_name": "",
    "aux_main_key": "",
    "aux_key": "",
    "aux_header_prefix": "",
    "aux_row_prefix": DEFAULT_ROW_PREFIX,
    "aux_hidden_columns": "[]",
    "last_folder": "",
    "sets_file_folder": "",
    "priority": "[]",
    "column_sets": "[]",
    "color_rules": "[]",
    "exclude_sets": "[]",
    "active_exclude_set": "",
}

FILE_COMMENT = [
    "CSV ビュアー（csv_viewer）の設定ファイル。",
    "各項目の上の ; で始まる行は説明で、アプリは読みません。アプリを閉じてから書き換えてください。",
    "このファイルを消すと、すべての設定が初期状態に戻ります。",
]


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


def annotate_ini_text(text: str) -> str:
    """INI の文字列に説明コメントを書き足す（前に書いた説明は消してから書き直す）。"""
    lines = [line for line in text.splitlines() if not line.lstrip().startswith(";")]
    while lines and not lines[0].strip():
        lines.pop(0)
    out = ["; " + line for line in FILE_COMMENT] + [""]
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.startswith("[") else ""
        if key in KEY_COMMENTS:
            if out and out[-1].strip() and not out[-1].startswith("["):
                out.append("")
            out.extend("; " + comment for comment in KEY_COMMENTS[key])
        out.append(line)
    return "\n".join(out) + "\n"


class AppSettings:
    def __init__(self, settings: QSettings | None = None):
        self._s = settings or QSettings(str(default_settings_path()), QSettings.Format.IniFormat)

    # QSettings はリストや真偽値の戻り値の型が環境で揺れるため、文字列で保存する。

    def _int(self, key: str, default: int) -> int:
        try:
            return int(str(self._s.value(key, default)))
        except ValueError:
            return default

    @property
    def last_folder(self) -> str:
        return str(self._s.value("last_folder", "") or "")

    @last_folder.setter
    def last_folder(self, value: str) -> None:
        self._s.setValue("last_folder", value)

    @property
    def sets_file_folder(self) -> str:
        """列セットや日本語名をインポート／エクスポートしたときのフォルダ。"""
        return str(self._s.value("sets_file_folder", "") or "")

    @sets_file_folder.setter
    def sets_file_folder(self, value: str) -> None:
        self._s.setValue("sets_file_folder", value)

    @property
    def font_size(self) -> int | None:
        """表の文字サイズ（pt）。保存がなければ None（OS の標準）。"""
        try:
            value = int(str(self._s.value("font_size", "")))
        except ValueError:
            return None
        return value if MIN_FONT_SIZE <= value <= MAX_FONT_SIZE else None

    @font_size.setter
    def font_size(self, value: int) -> None:
        self._s.setValue("font_size", int(value))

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
        return max(MIN_CACHE_LIMIT_MB, self._int("cache_limit_mb", DEFAULT_CACHE_LIMIT_MB))

    @cache_limit_mb.setter
    def cache_limit_mb(self, value: int) -> None:
        self._s.setValue("cache_limit_mb", max(MIN_CACHE_LIMIT_MB, int(value)))

    @property
    def file_pattern(self) -> str:
        """読み込むファイル名の形（# が番号）。おかしな値なら標準の形。"""
        value = str(self._s.value("file_pattern", DEFAULT_FILE_PATTERN) or "").strip()
        return value if check_file_pattern(value) is None else DEFAULT_FILE_PATTERN

    @file_pattern.setter
    def file_pattern(self, value: str) -> None:
        self._s.setValue("file_pattern", value.strip())

    # ---- 補助 CSV ----

    def aux_settings(self) -> AuxSettings:
        def text(key: str, default: str = "") -> str:
            value = self._s.value(key, default)
            return default if value is None else str(value)

        file_name = text("aux_file_name").strip()
        if check_aux_file_name(file_name):
            file_name = ""
        try:
            hidden = json.loads(text("aux_hidden_columns", "[]"))
        except json.JSONDecodeError:
            hidden = []
        if not isinstance(hidden, list):
            hidden = []
        return AuxSettings(
            file_name=file_name,
            main_key=text("aux_main_key").strip(),
            aux_key=text("aux_key").strip(),
            header_prefix=text("aux_header_prefix"),
            row_prefix=text("aux_row_prefix", DEFAULT_ROW_PREFIX),
            hidden_columns=tuple(str(name) for name in hidden),
        )

    def set_aux_settings(self, value: AuxSettings) -> None:
        self._s.setValue("aux_file_name", value.file_name.strip())
        self._s.setValue("aux_main_key", value.main_key.strip())
        self._s.setValue("aux_key", value.aux_key.strip())
        self._s.setValue("aux_header_prefix", value.header_prefix)
        self._s.setValue("aux_row_prefix", value.row_prefix)
        self._s.setValue(
            "aux_hidden_columns", json.dumps(list(value.hidden_columns), ensure_ascii=False)
        )

    def color_rules(self) -> list[ColorRule]:
        return rules_from_json(str(self._s.value("color_rules", "[]")))

    def set_color_rules(self, rules: list[ColorRule]) -> None:
        self._s.setValue("color_rules", rules_to_json(rules))

    def column_sets(self) -> list[ColumnSet]:
        return sets_from_json(str(self._s.value("column_sets", "[]")))

    def set_column_sets(self, sets: list[ColumnSet]) -> None:
        self._s.setValue("column_sets", sets_to_json(sets))

    # ---- 変化フィルタ ----

    def exclude_sets(self) -> list[ColumnSet]:
        return sets_from_json(str(self._s.value("exclude_sets", "[]")))

    def set_exclude_sets(self, sets: list[ColumnSet]) -> None:
        self._s.setValue("exclude_sets", sets_to_json(sets))

    @property
    def active_exclude_set(self) -> str:
        """使う除外リストの名前。空なら除外なし。"""
        return str(self._s.value("active_exclude_set", "") or "")

    @active_exclude_set.setter
    def active_exclude_set(self, name: str) -> None:
        self._s.setValue("active_exclude_set", name)

    # ---- 日本語名 ----

    def c_source_spec(self) -> CSourceSpec:
        return CSourceSpec(
            struct_type=str(self._s.value("c_struct_type", DEFAULT_STRUCT_TYPE) or "").strip()
            or DEFAULT_STRUCT_TYPE,
            array_name=str(self._s.value("c_array_name", DEFAULT_ARRAY_NAME) or "").strip()
            or DEFAULT_ARRAY_NAME,
            column_field=self._int("c_column_name_field", DEFAULT_COLUMN_FIELD),
            japanese_field=self._int("c_japanese_name_field", DEFAULT_JAPANESE_FIELD),
        )

    def set_c_source_spec(self, spec: CSourceSpec) -> None:
        self._s.setValue("c_struct_type", spec.struct_type)
        self._s.setValue("c_array_name", spec.array_name)
        self._s.setValue("c_column_name_field", int(spec.column_field))
        self._s.setValue("c_japanese_name_field", int(spec.japanese_field))

    @property
    def c_source_file(self) -> str:
        return str(self._s.value("c_source_file", "") or "")

    @c_source_file.setter
    def c_source_file(self, value: str) -> None:
        self._s.setValue("c_source_file", value)

    def column_names(self) -> list[tuple[str, str]]:
        return names_from_json(str(self._s.value("column_names", "[]")))

    def set_column_names(self, entries: list[tuple[str, str]]) -> None:
        self._s.setValue("column_names", names_to_json(entries))

    # ---- ウィンドウ ----

    @property
    def geometry(self) -> QByteArray | None:
        value = self._s.value("window_geometry")
        return value if isinstance(value, QByteArray) else None

    @geometry.setter
    def geometry(self, value: QByteArray) -> None:
        self._s.setValue("window_geometry", value)

    # ---- 書き出し ----

    def sync(self) -> None:
        self._s.sync()

    def write_defaults(self) -> None:
        """まだない項目を標準の値で書いておく。"""
        for key, value in DEFAULT_VALUES.items():
            if not self._s.contains(key):
                self._s.setValue(key, value)

    def annotate(self) -> None:
        """標準の値を書き、保存して、INI に説明コメントを書き足す。"""
        self.write_defaults()
        self._s.sync()
        if self._s.format() != QSettings.Format.IniFormat:
            return
        path = Path(self._s.fileName())
        try:
            text = path.read_text(encoding="utf-8")
            annotated = annotate_ini_text(text)
            if annotated != text:
                path.write_text(annotated, encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            pass  # 説明が書けなくても設定は保存済み
