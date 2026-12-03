"""アプリの設定の保存と読み込み。

レジストリは使わず、TOML ファイル（csv_viewer.toml）に保存する。列の日本語名は件数が多いので、
隣の csv_viewer_names.csv（BOM 付き UTF-8）に分けて置く。置き場所は exe と同じフォルダ
（開発中はプロジェクトのフォルダ）。そこに書き込めないときは %APPDATA%\\csv_viewer\\ に置く。

- 設定を変えるたびにファイル全体を書き直す。説明のコメントは毎回付け直す（手で書いたコメントは残らない）。
- 書く前に、読み込んだ後に外でファイルが変わっていないかを確かめ、変わっていれば on_conflict で聞く。
- 読めない TOML は .broken に名前を変えて残し、標準の設定で始める（problem に理由）。
- csv_viewer.toml がなく前の csv_viewer.ini があれば、1 回だけ移して ini は .ini.old に名前を変える。
"""

from __future__ import annotations

import json
import os
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .aux_csv import DEFAULT_ROW_PREFIX, AuxSettings, check_aux_file_name
from .coloring import OPERATORS, ColorRule, rules_from_json, rules_to_json
from .column_names import (
    DEFAULT_ARRAY_NAME,
    DEFAULT_COLUMN_FIELD,
    DEFAULT_JAPANESE_FIELD,
    DEFAULT_STRUCT_TYPE,
    CSourceSpec,
    load_names_csv,
    names_from_json,
    save_names_csv,
)
from .column_sets import ColumnSet, sets_from_json
from .loader import DEFAULT_FILE_PATTERN, check_file_pattern
from .pattern_import import (
    DEFAULT_PATTERN_COLOR,
    PatternSettings,
    SpecialColumn,
    check_cell,
    value_key,
)

ORGANIZATION = "csv_viewer"
APPLICATION = "csv_viewer"
SETTINGS_FILE_NAME = "csv_viewer.toml"
NAMES_FILE_NAME = "csv_viewer_names.csv"
OLD_SETTINGS_FILE_NAME = "csv_viewer.ini"
DEFAULT_CACHE_LIMIT_MB = 1000
MIN_CACHE_LIMIT_MB = 100
MIN_FONT_SIZE = 6
MAX_FONT_SIZE = 32


@dataclass(frozen=True)
class WindowGeometry:
    """ウィンドウの位置と大きさ（最大化する前の大きさ）。"""

    x: int
    y: int
    width: int
    height: int
    maximized: bool = False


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


# ---- 値（ファイルの中身を Python の値にしたもの） ----


def default_values() -> dict:
    """すべての項目の標準の値。"""
    return {
        "font_size": None,
        "combine_files": False,
        "file_pattern": DEFAULT_FILE_PATTERN,
        "cache_limit_mb": DEFAULT_CACHE_LIMIT_MB,
        "priority": [],
        "column_sets": [],
        "active_exclude_set": "",
        "exclude_sets": [],
        "color_rules": [],
        "aux": AuxSettings(),
        "pattern": PatternSettings(),
        "c_source_file": "",
        "c_source_spec": CSourceSpec(),
        "window": None,
        "last_folder": "",
        "sets_file_folder": "",
    }


def _is_color(text: str) -> bool:
    return len(text) == 7 and text[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in text[1:])


def clean_pattern_settings(raw: dict) -> PatternSettings:
    """試験パターンの設定。おかしな値は標準の値にする（列名とシート名は空白も含めてそのまま）。"""
    default = PatternSettings()
    time_cell = _text(raw.get("time_cell")).strip().upper()
    column_cell = _text(raw.get("column_cell")).strip().upper()
    color = _text(raw.get("color")).strip()
    return PatternSettings(
        sheet=_text(raw.get("sheet")),
        time_cell=time_cell if time_cell and check_cell(time_cell) is None else default.time_cell,
        column_cell=column_cell if column_cell and check_cell(column_cell) is None else default.column_cell,
        time_column=_text(raw.get("time_column")),
        color=color.lower() if _is_color(color) else DEFAULT_PATTERN_COLOR,
        special=_clean_special(raw.get("special")),
    )


def _clean_special(raw) -> tuple[SpecialColumn, ...]:
    """特殊な列の一覧。列名が空・色がおかしいものは捨てる。同じ値が 2 回あれば上のもの。"""
    specials = []
    for entry in raw if isinstance(raw, (list, tuple)) else []:
        if isinstance(entry, SpecialColumn):
            column, pairs = entry.column, list(entry.colors)
        elif isinstance(entry, dict):
            column = _text(entry.get("column"))
            colors = entry.get("colors")
            pairs = list(colors.items()) if isinstance(colors, dict) else []
        else:
            continue
        if not column.strip() or any(s.column == column for s in specials):
            continue
        seen: set[str] = set()
        cleaned = []
        for value, color in pairs:
            value = str(value)
            color = color.strip() if isinstance(color, str) else ""
            key = value_key(value)
            if not key or key in seen or not _is_color(color):
                continue
            seen.add(key)
            cleaned.append((value, color.lower()))
        specials.append(SpecialColumn(column, tuple(cleaned)))
    return tuple(specials)


def _text(value, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _int(value, default: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _names(value) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _table(data: dict, key: str) -> dict:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def _tables(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def values_from_toml(data: dict) -> dict:
    """TOML を読んだ辞書から値を作る。形の違う値や知らない項目は無視して標準の値にする。"""
    values = default_values()
    display = _table(data, "display")
    size = _int(display.get("font_size"), 0)
    values["font_size"] = size if MIN_FONT_SIZE <= size <= MAX_FONT_SIZE else None
    values["combine_files"] = display.get("combine_files") is True

    files = _table(data, "files")
    pattern = _text(files.get("file_pattern"), DEFAULT_FILE_PATTERN).strip()
    values["file_pattern"] = pattern if check_file_pattern(pattern) is None else DEFAULT_FILE_PATTERN
    values["cache_limit_mb"] = max(
        MIN_CACHE_LIMIT_MB, _int(files.get("cache_limit_mb"), DEFAULT_CACHE_LIMIT_MB)
    )

    values["priority"] = _names(_table(data, "priority").get("columns"))
    values["column_sets"] = sets_from_json(json.dumps(_tables(data.get("column_sets"))))
    exclude = _table(data, "exclude")
    values["active_exclude_set"] = _text(exclude.get("active"))
    values["exclude_sets"] = sets_from_json(json.dumps(_tables(exclude.get("sets"))))

    rules = []
    for rule in _tables(data.get("color_rules")):
        rule = dict(rule)
        rule["conditions"] = [
            {**c, "op": c.get("test", c.get("op", ""))} for c in _tables(rule.get("conditions"))
        ]
        rules.append(rule)
    values["color_rules"] = rules_from_json(json.dumps(rules, ensure_ascii=False))

    aux = _table(data, "aux")
    file_name = _text(aux.get("file_name")).strip()
    values["aux"] = AuxSettings(
        file_name="" if check_aux_file_name(file_name) else file_name,
        main_key=_text(aux.get("main_key")),
        aux_key=_text(aux.get("aux_key")),
        header_prefix=_text(aux.get("header_prefix")),
        row_prefix=_text(aux.get("row_prefix"), DEFAULT_ROW_PREFIX),
        hidden_columns=tuple(_names(aux.get("hidden_columns"))),
    )

    values["pattern"] = clean_pattern_settings(_table(data, "test_pattern"))

    source = _table(data, "c_source")
    values["c_source_file"] = _text(source.get("file"))
    values["c_source_spec"] = CSourceSpec(
        struct_type=_text(source.get("struct_type")).strip() or DEFAULT_STRUCT_TYPE,
        array_name=_text(source.get("array_name")).strip() or DEFAULT_ARRAY_NAME,
        column_field=_int(source.get("column_field"), DEFAULT_COLUMN_FIELD),
        japanese_field=_int(source.get("japanese_field"), DEFAULT_JAPANESE_FIELD),
    )

    window = _table(data, "window")
    width, height = _int(window.get("width"), 0), _int(window.get("height"), 0)
    if width > 0 and height > 0:
        values["window"] = WindowGeometry(
            _int(window.get("x"), 0),
            _int(window.get("y"), 0),
            width,
            height,
            window.get("maximized") is True,
        )

    state = _table(data, "state")
    values["last_folder"] = _text(state.get("last_folder"))
    values["sets_file_folder"] = _text(state.get("sets_file_folder"))
    return values


# ---- 書き出し ----


def toml_string(text: str) -> str:
    """TOML の文字列。JSON の書き方と同じだが、DEL は TOML ではそのまま書けないので逃がす。"""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def toml_names(names) -> str:
    """文字列の配列。長いときは 1 行に 1 つずつ書く。"""
    items = [toml_string(name) for name in names]
    one_line = "[" + ", ".join(items) + "]"
    if len(one_line) <= 80:
        return one_line
    return "[\n" + "".join(f"    {item},\n" for item in items) + "]"


def _comments(lines: list[str]) -> list[str]:
    return ["# " + line for line in lines]


def _op_list() -> list[str]:
    return [f"  {op}: {label}" for op, label, _count in OPERATORS]


FILE_COMMENT = [
    "CSV ビュアー（csv_viewer）の設定ファイル（TOML 形式）。",
    "# で始まる行は説明で、アプリは読みません。アプリは設定を変えるたびにこのファイルを書き直し、",
    "説明は付け直します（自分で書いたコメントや並べ替えは残りません）。",
    "アプリを開いたまま書き換えたときは、「設定」→「設定ファイルを読み直す」で読み込めます。",
    "このファイルを消すと、すべての設定が初期状態に戻ります。",
    f"列の日本語名は隣の {NAMES_FILE_NAME}（1 列目が列名、2 列目が日本語名）にあります。",
]


def values_to_toml(values: dict) -> str:
    """値を、説明のコメント付きの TOML にする。標準の値の項目もすべて書く。"""
    out: list[str] = _comments(FILE_COMMENT)

    def section(name: str, comment: list[str]) -> None:
        out.append("")
        out.extend(_comments(comment))
        out.append(f"[{name}]")

    def item(key: str, value: str, comment: list[str] | None = None) -> None:
        if comment:
            out.extend(_comments(comment))
        out.append(f"{key} = {value}")

    section("display", ["表示"])
    item(
        "font_size",
        str(values["font_size"] or 0),
        [f"表の文字サイズ（pt、{MIN_FONT_SIZE}〜{MAX_FONT_SIZE}）。0 なら Windows の標準のサイズ。"],
    )
    item(
        "combine_files",
        "true" if values["combine_files"] else "false",
        [
            "「全部つなげて表示」（全ファイルを 1 つの表にする）。true ならフォルダを開いたときにつなげる。",
            "メニューでオン／オフを切り替えるとアプリが書き換える。",
        ],
    )

    section("files", ["読み込むファイル"])
    item(
        "file_pattern",
        toml_string(values["file_pattern"]),
        [
            "読み込むファイル名の形。# が番号の部分（例: OC_#.csv、LOG_#.csv、OC_#_result.csv）。",
            f"大文字小文字は区別しない。標準は {DEFAULT_FILE_PATTERN}。",
        ],
    )
    item(
        "cache_limit_mb",
        str(values["cache_limit_mb"]),
        [
            "読み込んだ CSV をメモリに残しておく上限（MB の目安）。超えたら長く見ていないタブから捨てる。",
            f"標準は {DEFAULT_CACHE_LIMIT_MB}、最小 {MIN_CACHE_LIMIT_MB}。",
        ],
    )

    section("priority", ["優先列（固定列のすぐ右に並べる列）"])
    item("columns", toml_names(values["priority"]), ["列名の一覧。列名は完全一致（大文字小文字・前後の空白も区別する）。"])

    out.append("")
    out.extend(
        _comments(
            [
                "列セット（名前を付けた優先列の並び）。1 つごとに [[column_sets]] を書く。",
                "上から 9 個までは Ctrl+1〜Ctrl+9 で切り替える。「列」→「列セットの管理…」でも編集できる。",
                "例:",
                "  [[column_sets]]",
                '  name = "売上"',
                '  columns = ["sales", "cost"]',
            ]
        )
    )
    for column_set in values["column_sets"]:
        out.append("[[column_sets]]")
        item("name", toml_string(column_set.name))
        item("columns", toml_names(column_set.columns))
        out.append("")

    section(
        "exclude",
        [
            "変化フィルタ（変化した行だけ・変化したセルを強調）の除外リスト。",
            "除外リストは 1 つごとに [[exclude.sets]] を書く（name と、変化を比べない列名の columns）。",
            "「表示」→「除外リストの編集…」でも編集できる。",
        ],
    )
    item(
        "active",
        toml_string(values["active_exclude_set"]),
        ["使う除外リストの名前。空欄なら「除外なし」（固定列のほかは全列を比べる）。"],
    )
    for exclude_set in values["exclude_sets"]:
        out.append("")
        out.append("[[exclude.sets]]")
        item("name", toml_string(exclude_set.name))
        item("columns", toml_names(exclude_set.columns))

    out.append("")
    out.extend(
        _comments(
            [
                "行の色のルール。1 つごとに [[color_rules]] を書き、条件は [[color_rules.conditions]] で 1 つずつ書く",
                "（条件がすべて当てはまる行に色をつける）。「行の色」→「色のルール…」でも編集できる。",
                "test に使えるもの:",
                *_op_list(),
                "value2 は between の上の値。",
            ]
        )
    )
    for rule in values["color_rules"]:
        out.append("[[color_rules]]")
        item("name", toml_string(rule.name))
        item("color", toml_string(rule.color))
        item("enabled", "true" if rule.enabled else "false")
        for condition in rule.conditions:
            out.append("  [[color_rules.conditions]]")
            out.append(f"  column = {toml_string(condition.column)}")
            out.append(f"  test = {toml_string(condition.op)}")
            out.append(f"  value = {toml_string(condition.value)}")
            if condition.value2:
                out.append(f"  value2 = {toml_string(condition.value2)}")
        out.append("")

    aux: AuxSettings = values["aux"]
    section("aux", ["補助 CSV の差し込み（「設定」→「設定…」→「補助 CSV」でも変えられる）"])
    item(
        "file_name",
        toml_string(aux.file_name),
        [
            "差し込む補助 CSV のファイル名（開いたフォルダの直下から読む）。空欄なら差し込みを使わない。",
            "# を入れると（例: event_#.csv）、当てはまるファイルを番号の順につなげて 1 つの補助 CSV にする。",
        ],
    )
    item(
        "main_key",
        toml_string(aux.main_key),
        [
            "メインの CSV のキー列の列名。空欄なら aux_key と同じ名前の列（なければ 1 列目）。",
            "列名は完全一致（大文字小文字・前後の空白も区別する）。",
        ],
    )
    item(
        "aux_key",
        toml_string(aux.aux_key),
        [
            "補助 CSV のキー列の列名。空欄なら main_key と同じ名前の列（なければ 1 列目）。",
            'メインと名前が違ってもよい（例: main_key = "date"、aux_key = " date"）。',
        ],
    )
    item("header_prefix", toml_string(aux.header_prefix), ["補助の列の見出しの頭に付ける文字。空欄なら列名そのまま。"])
    item("row_prefix", toml_string(aux.row_prefix), [f"補助の行の行番号の頭に付ける文字。標準は {DEFAULT_ROW_PREFIX}"])
    item("hidden_columns", toml_names(aux.hidden_columns), ["表示しない補助の列の列名の一覧。"])

    spec: CSourceSpec = values["c_source_spec"]
    pattern: PatternSettings = values["pattern"]
    section("test_pattern", ["試験パターン（xlsm）の取り込み（「設定」→「設定…」→「試験パターン」でも変えられる）"])
    item("sheet", toml_string(pattern.sheet), ["読むシートの名前。空欄ならいちばん左のシート。"])
    item("time_cell", toml_string(pattern.time_cell), ["時刻の先頭のセル。ここから下へ、最初の空欄の手前まで読む。"])
    item("column_cell", toml_string(pattern.column_cell), ["列名の先頭のセル。ここから右へ、最初の空欄の手前まで読む。"])
    item(
        "time_column",
        toml_string(pattern.time_column),
        [
            "メインの CSV の時刻の列名。空欄なら補助 CSV のキー列と同じ列。",
            "時・分・秒だけで比べる（日付は無視し、秒より細かいところは切り捨てる）。",
        ],
    )
    item(
        "color",
        toml_string(pattern.color),
        ["試験パターンの時刻の行を塗る標準の色（#rrggbb）。特殊な列に値がないか、一覧にない値の時刻に使う。"],
    )
    out.extend(
        _comments(
            [
                "特殊な列（優先列に入れず、値ごとに時刻の行の色を変える）。1 列ごとに [[test_pattern.special]] を書く。",
                "上ほど優先（同じ時刻に複数の特殊な列の値があれば、一覧にある値を持つ上の列の色）。",
                "値は前後の空白を無視して比べ、数値なら 1 と 1.0 は同じ。例:",
                "  [[test_pattern.special]]",
                '  column = "mode"',
                '  colors = { "ON" = "#ffb3b3", "OFF" = "#d9d9d9" }',
            ]
        )
    )
    for special in pattern.special:
        out.append("[[test_pattern.special]]")
        item("column", toml_string(special.column))
        pairs = ", ".join(f"{toml_string(value)} = {toml_string(color)}" for value, color in special.colors)
        item("colors", "{ " + pairs + " }" if pairs else "{}")
        out.append("")

    section("c_source", ["列の日本語名を取り出す C のソース（「設定」→「設定…」→「日本語名」でも変えられる）"])
    item("file", toml_string(values["c_source_file"]), ["C のソースファイルの場所。"])
    item(
        "struct_type",
        toml_string(spec.struct_type),
        [f"「型名 配列名[] = {{ ... }};」の型名の部分。標準は {DEFAULT_STRUCT_TYPE}"],
    )
    item("array_name", toml_string(spec.array_name), [f"配列の名前。標準は {DEFAULT_ARRAY_NAME}"])
    item(
        "column_field",
        str(spec.column_field),
        [f"配列の各要素 {{ ... }} の何番目（1 始まり）に CSV の列名が入っているか。標準は {DEFAULT_COLUMN_FIELD}"],
    )
    item(
        "japanese_field",
        str(spec.japanese_field),
        [f"配列の各要素 {{ ... }} の何番目（1 始まり）に日本語名が入っているか。標準は {DEFAULT_JAPANESE_FIELD}"],
    )

    window: WindowGeometry | None = values["window"]
    section(
        "window",
        ["ウィンドウの位置と大きさ（終了時にアプリが書く。width か height が 0 なら初期の大きさ）"],
    )
    item("x", str(window.x if window else 0))
    item("y", str(window.y if window else 0))
    item("width", str(window.width if window else 0))
    item("height", str(window.height if window else 0))
    item("maximized", "true" if window and window.maximized else "false")

    section("state", ["アプリが覚えておくだけの値"])
    item(
        "last_folder",
        toml_string(values["last_folder"]),
        ["前回開いたフォルダ（「フォルダを開く…」の最初の場所に使うだけ。自動では読まない）。"],
    )
    item(
        "sets_file_folder",
        toml_string(values["sets_file_folder"]),
        ["列セットや日本語名をインポート／エクスポートしたときのフォルダ。"],
    )
    return "\n".join(out).replace("\n\n\n", "\n\n") + "\n"


# ---- 前の INI から移す ----


def values_from_old_ini(path: Path) -> tuple[dict, list[tuple[str, str]]]:
    """前の csv_viewer.ini（QSettings の INI）の値と日本語名。ウィンドウの位置は移さない。"""
    from PySide6.QtCore import QSettings

    s = QSettings(str(path), QSettings.Format.IniFormat)

    def text(key: str, default: str = "") -> str:
        value = s.value(key, default)
        return default if value is None else str(value)

    def number(key: str, default: int) -> int:
        try:
            return int(text(key, str(default)))
        except ValueError:
            return default

    def names(key: str) -> list[str]:
        try:
            value = json.loads(text(key, "[]"))
        except json.JSONDecodeError:
            return []
        return [str(v) for v in value] if isinstance(value, list) else []

    values = default_values()
    size = number("font_size", 0)
    values["font_size"] = size if MIN_FONT_SIZE <= size <= MAX_FONT_SIZE else None
    pattern = text("file_pattern", DEFAULT_FILE_PATTERN).strip()
    values["file_pattern"] = pattern if check_file_pattern(pattern) is None else DEFAULT_FILE_PATTERN
    values["cache_limit_mb"] = max(MIN_CACHE_LIMIT_MB, number("cache_limit_mb", DEFAULT_CACHE_LIMIT_MB))
    values["priority"] = names("priority") if s.contains("priority") else names("priority_header")
    values["column_sets"] = sets_from_json(text("column_sets", "[]"))
    values["active_exclude_set"] = text("active_exclude_set")
    values["exclude_sets"] = sets_from_json(text("exclude_sets", "[]"))
    values["color_rules"] = rules_from_json(text("color_rules", "[]"))
    file_name = text("aux_file_name").strip()
    values["aux"] = AuxSettings(
        file_name="" if check_aux_file_name(file_name) else file_name,
        main_key=text("aux_main_key"),
        aux_key=text("aux_key"),
        header_prefix=text("aux_header_prefix"),
        row_prefix=text("aux_row_prefix", DEFAULT_ROW_PREFIX),
        hidden_columns=tuple(names("aux_hidden_columns")),
    )
    values["c_source_file"] = text("c_source_file")
    values["c_source_spec"] = CSourceSpec(
        struct_type=text("c_struct_type").strip() or DEFAULT_STRUCT_TYPE,
        array_name=text("c_array_name").strip() or DEFAULT_ARRAY_NAME,
        column_field=number("c_column_name_field", DEFAULT_COLUMN_FIELD),
        japanese_field=number("c_japanese_name_field", DEFAULT_JAPANESE_FIELD),
    )
    values["last_folder"] = text("last_folder")
    values["sets_file_folder"] = text("sets_file_folder")
    return values, names_from_json(text("column_names", "[]"))


def _rename_aside(path: Path, suffix: str) -> Path:
    """path を path+suffix に名前を変えて残す（同じ名前があれば上書き）。"""
    target = path.with_name(path.name + suffix)
    os.replace(path, target)
    return target


class AppSettings:
    """設定の値を持ち、変えるたびに TOML ファイルに書く。

    on_conflict: 書く前にファイルが外で変わっていたら呼ぶ。True を返せば読み直す（アプリの変更は捨てる）、
                 False なら上書きする。None なら上書きする。
    on_reloaded: on_conflict で読み直したあとに呼ぶ（画面に反映するため）。
    on_error: 書けなかったときに理由を渡して呼ぶ。
    """

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else default_settings_path()
        self.names_path = self.path.with_name(NAMES_FILE_NAME)
        self.problem = ""  # 読み込みで困ったこと（起動時に知らせる）。なければ空
        self.on_conflict: Callable[[], bool] | None = None
        self.on_reloaded: Callable[[], None] | None = None
        self.on_error: Callable[[str], None] | None = None
        self._values = default_values()
        self._names: list[tuple[str, str]] = []
        self._written: bytes | None = None  # 最後に読んだか書いたファイルの中身
        self._load()

    # ---- 読み込み・書き出し ----

    def _load(self) -> None:
        self.problem = ""
        old = self.path.with_name(OLD_SETTINGS_FILE_NAME)
        if not self.path.exists() and old.exists():
            self._migrate(old)
            return
        self._values = default_values()
        self._names = self._load_names()
        if not self.path.exists():
            self._write()  # 項目がすべて分かるよう、標準の値で作っておく
            return
        try:
            data = self.path.read_bytes()
            parsed = tomllib.loads(data.decode("utf-8-sig"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            self._set_aside_broken(error)
            return
        self._values = values_from_toml(parsed)
        self._written = data

    def _load_names(self) -> list[tuple[str, str]]:
        if not self.names_path.exists():
            return []
        try:
            return load_names_csv(self.names_path)
        except ValueError as error:
            self.problem = f"日本語名のファイル {self.names_path.name} を読めませんでした: {error}"
            return []

    def _set_aside_broken(self, error: Exception) -> None:
        try:
            broken = _rename_aside(self.path, ".broken")
            kept = f"{broken.name} に名前を変えて残し、"
        except OSError:
            kept = ""
        self.problem = (
            f"設定ファイル {self.path.name} を読めませんでした（{error}）。"
            f"{kept}標準の設定で始めました。"
        )
        self._values = default_values()
        self._written = None
        self._write()

    def _migrate(self, old: Path) -> None:
        try:
            self._values, self._names = values_from_old_ini(old)
        except Exception as error:  # noqa: BLE001  移せなくても標準の設定で起動する
            self.problem = f"前の設定ファイル {old.name} を移せませんでした（{error}）。"
            self._values, self._names = default_values(), []
        self._write()
        if self._names:
            self._write_names()
        try:
            _rename_aside(old, ".old")
        except OSError:
            pass

    def reload(self) -> None:
        """ファイルから読み直す（手で直した内容を使う）。"""
        self._written = None
        self._load()

    def _write(self) -> None:
        data = values_to_toml(self._values).encode("utf-8")
        try:
            self.path.write_bytes(data)
        except OSError as error:
            if self.on_error is not None:
                self.on_error(f"設定ファイルを保存できませんでした: {error}")
            return
        self._written = data

    def _changed_outside(self) -> bool:
        if self._written is None or not self.path.exists():
            return False
        try:
            return self.path.read_bytes() != self._written
        except OSError:
            return False

    def save(self) -> None:
        """今の値をファイルに書く。外で変わっていたら聞く（読み直すなら書かない）。"""
        if self._changed_outside() and self.on_conflict is not None and self.on_conflict():
            self.reload()
            if self.on_reloaded is not None:
                self.on_reloaded()
            return
        self._write()

    def _set(self, key: str, value) -> None:
        if self._values[key] == value:
            return
        self._values[key] = value
        self.save()

    def _write_names(self) -> None:
        try:
            save_names_csv(self.names_path, self._names)
        except OSError as error:
            if self.on_error is not None:
                self.on_error(f"日本語名のファイルを保存できませんでした: {error}")

    # ---- 値 ----

    @property
    def last_folder(self) -> str:
        return self._values["last_folder"]

    @last_folder.setter
    def last_folder(self, value: str) -> None:
        self._set("last_folder", str(value))

    @property
    def sets_file_folder(self) -> str:
        """列セットや日本語名をインポート／エクスポートしたときのフォルダ。"""
        return self._values["sets_file_folder"]

    @sets_file_folder.setter
    def sets_file_folder(self, value: str) -> None:
        self._set("sets_file_folder", str(value))

    @property
    def combine_files(self) -> bool:
        """「全部つなげて表示」を使うか（オン／オフを次回に引き継ぐ）。"""
        return self._values["combine_files"]

    @combine_files.setter
    def combine_files(self, value: bool) -> None:
        self._set("combine_files", bool(value))

    @property
    def font_size(self) -> int | None:
        """表の文字サイズ（pt）。決めていなければ None（OS の標準）。"""
        return self._values["font_size"]

    @font_size.setter
    def font_size(self, value: int) -> None:
        value = int(value)
        self._set("font_size", value if MIN_FONT_SIZE <= value <= MAX_FONT_SIZE else None)

    def priority(self) -> list[str]:
        return list(self._values["priority"])

    def set_priority(self, names: list[str]) -> None:
        self._set("priority", [str(n) for n in names])

    @property
    def cache_limit_mb(self) -> int:
        """読み込んだ CSV をメモリに残しておく上限（MB の目安）。"""
        return self._values["cache_limit_mb"]

    @cache_limit_mb.setter
    def cache_limit_mb(self, value: int) -> None:
        self._set("cache_limit_mb", max(MIN_CACHE_LIMIT_MB, int(value)))

    @property
    def file_pattern(self) -> str:
        """読み込むファイル名の形（# が番号）。"""
        return self._values["file_pattern"]

    @file_pattern.setter
    def file_pattern(self, value: str) -> None:
        value = value.strip()
        self._set("file_pattern", value if check_file_pattern(value) is None else DEFAULT_FILE_PATTERN)

    def pattern_settings(self) -> PatternSettings:
        return self._values["pattern"]

    def set_pattern_settings(self, value: PatternSettings) -> None:
        self._set("pattern", clean_pattern_settings(value.__dict__))

    def aux_settings(self) -> AuxSettings:
        return self._values["aux"]

    def set_aux_settings(self, value: AuxSettings) -> None:
        # キー列の列名は空白も含めてそのまま（列名は完全一致で探す）。
        self._set("aux", AuxSettings(
            file_name=value.file_name.strip(),
            main_key=value.main_key,
            aux_key=value.aux_key,
            header_prefix=value.header_prefix,
            row_prefix=value.row_prefix,
            hidden_columns=tuple(value.hidden_columns),
        ))

    def color_rules(self) -> list[ColorRule]:
        return rules_from_json(rules_to_json(self._values["color_rules"]))

    def set_color_rules(self, rules: list[ColorRule]) -> None:
        self._set("color_rules", rules_from_json(rules_to_json(rules)))

    def column_sets(self) -> list[ColumnSet]:
        return [ColumnSet(s.name, list(s.columns)) for s in self._values["column_sets"]]

    def set_column_sets(self, sets: list[ColumnSet]) -> None:
        self._set("column_sets", [ColumnSet(s.name, list(s.columns)) for s in sets])

    def exclude_sets(self) -> list[ColumnSet]:
        return [ColumnSet(s.name, list(s.columns)) for s in self._values["exclude_sets"]]

    def set_exclude_sets(self, sets: list[ColumnSet]) -> None:
        self._set("exclude_sets", [ColumnSet(s.name, list(s.columns)) for s in sets])

    @property
    def active_exclude_set(self) -> str:
        """使う除外リストの名前。空なら除外なし。"""
        return self._values["active_exclude_set"]

    @active_exclude_set.setter
    def active_exclude_set(self, name: str) -> None:
        self._set("active_exclude_set", str(name))

    def c_source_spec(self) -> CSourceSpec:
        return self._values["c_source_spec"]

    def set_c_source_spec(self, spec: CSourceSpec) -> None:
        self._set("c_source_spec", spec)

    @property
    def c_source_file(self) -> str:
        return self._values["c_source_file"]

    @c_source_file.setter
    def c_source_file(self, value: str) -> None:
        self._set("c_source_file", str(value))

    def column_names(self) -> list[tuple[str, str]]:
        return list(self._names)

    def set_column_names(self, entries: list[tuple[str, str]]) -> None:
        entries = [(str(c), str(j)) for c, j in entries]
        if entries == self._names:
            return
        self._names = entries
        self._write_names()

    @property
    def window(self) -> WindowGeometry | None:
        return self._values["window"]

    @window.setter
    def window(self, value: WindowGeometry | None) -> None:
        self._set("window", value)
