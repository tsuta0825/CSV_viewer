"""試験パターン（xlsm）の取り込み（Qt に依存しない部分）。

シートの決まった場所から時刻（標準 B12 から下）と列名（標準 D8 から右）を読み、
時刻の行の範囲に値が 1 つ以上ある列の列名と、すべての時刻を取り出す。
時刻は時・分・秒だけで比べる（日付は無視し、メインの CSV の秒より細かいところは切り捨てる）。

特殊な列（設定で列名を決める）は優先列に入れず、その値で時刻の行の色を変える。
"""

from __future__ import annotations

import datetime as dt
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .table_data import TableData

PATTERN_SUFFIX = ".xlsm"
DEFAULT_TIME_CELL = "B12"
DEFAULT_COLUMN_CELL = "D8"
DEFAULT_PATTERN_COLOR = "#cfe3ff"
SECONDS_PER_DAY = 24 * 60 * 60

_CELL_PATTERN = re.compile(r"([A-Za-z]{1,3})([1-9][0-9]{0,6})")
# 文字の中の最初の時刻（h:mm か h:mm:ss）。秒より細かいところ（.987 など）は見ない。
_TIME_PATTERN = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))?")


@dataclass(frozen=True)
class SpecialColumn:
    """値で行の色を変える列。colors は (値, 色) の並び（値は value_key でそろえて比べる）。"""

    column: str
    colors: tuple[tuple[str, str], ...] = ()

    def color_of(self, key: str) -> str | None:
        for value, color in self.colors:
            if value_key(value) == key:
                return color
        return None


@dataclass(frozen=True)
class PatternSettings:
    """試験パターンをどこから読むか、どの列の時刻と比べるか、何色で塗るか。"""

    sheet: str = ""  # 空欄ならいちばん左のシート
    time_cell: str = DEFAULT_TIME_CELL  # 時刻の先頭のセル（ここから下へ）
    column_cell: str = DEFAULT_COLUMN_CELL  # 列名の先頭のセル（ここから右へ）
    time_column: str = ""  # メインの CSV の時刻の列名。空欄なら補助 CSV のキー列と同じ列
    color: str = DEFAULT_PATTERN_COLOR
    # 特殊な列（上ほど優先）。優先列に入れず、値で時刻の行の色を変える。
    special: tuple[SpecialColumn, ...] = ()


@dataclass
class ImportedPattern:
    path: Path
    columns: list[str]  # 値が 1 つ以上ある列の列名（特殊な列を除く。シートの左からの順）
    times: list[int]  # 時刻（0 時からの秒）。シートの上からの順
    warnings: list[str] = field(default_factory=list)
    # 列名 → 時刻（秒）→ 値（value_key でそろえたもの）。値のあるセルだけ。同じ時刻が 2 回あれば上の行。
    values: dict[str, dict[int, str]] = field(default_factory=dict)

    @property
    def time_set(self) -> frozenset[int]:
        return frozenset(self.times)

    def time_colors(self, settings: PatternSettings) -> dict[int, str]:
        """時刻ごとの色。特殊な列（上ほど優先）の値が一覧にあればその色、なければ標準の色。"""
        colors = dict.fromkeys(self.times, settings.color)
        for time in self.times:
            for special in settings.special:
                key = self.values.get(special.column, {}).get(time)
                color = special.color_of(key) if key is not None else None
                if color is not None:
                    colors[time] = color
                    break
        return colors

    def special_summary(self, settings: PatternSettings) -> list[str]:
        """特殊な列ごとの値の件数（例: 「特殊な列 mode: ON 5 個・OFF 3 個・一覧にない値 1 個」）。"""
        lines = []
        for special in settings.special:
            found = self.values.get(special.column)
            if found is None:
                lines.append(f"特殊な列 {special.column}: 試験パターンにありません")
                continue
            counts = Counter(found.values())
            parts = []
            unknown = 0
            for key, count in counts.items():
                if special.color_of(key) is None:
                    unknown += count
                else:
                    parts.append(f"{key} {count} 個")
            if unknown:
                parts.append(f"一覧にない値 {unknown} 個")
            lines.append(f"特殊な列 {special.column}: " + ("・".join(parts) if parts else "値なし"))
        return lines


class PatternError(Exception):
    """試験パターンを読めなかった（理由をそのまま画面に出す）。"""


def parse_cell(text: str) -> tuple[int, int] | None:
    """"B12" のようなセルの場所を (行, 列)（どちらも 1 始まり）にする。読めなければ None。"""
    match = _CELL_PATTERN.fullmatch(text.strip())
    if match is None:
        return None
    column = 0
    for ch in match.group(1).upper():
        column = column * 26 + ord(ch) - ord("A") + 1
    if column > 16384:  # XFD まで
        return None
    return int(match.group(2)), column


def check_cell(text: str) -> str | None:
    """セルの場所がおかしければ理由。"""
    if parse_cell(text) is None:
        return f"「{text}」はセルの場所として読めません（例: B12）。"
    return None


def cell_name(row: int, column: int) -> str:
    letters = ""
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return f"{letters}{row}"


def seconds_of_text(text: str) -> int | None:
    """文字の中の最初の時刻を 0 時からの秒にする（日付は無視し、秒より細かいところは切り捨てる）。"""
    match = _TIME_PATTERN.search(text)
    if match is None:
        return None
    hours, minutes = int(match.group(1)), int(match.group(2))
    seconds = int(match.group(3) or 0)
    if hours > 23 or minutes > 59 or seconds > 59:
        return None
    return hours * 3600 + minutes * 60 + seconds


def seconds_of_cell(value) -> int | None:
    """Excel のセルの時刻を 0 時からの秒にする。

    Excel の時刻は「1 日 = 1」の小数で、読むと 9:01:19.999999 のようにずれることがあるので、
    いちばん近い秒に丸める（Excel 側は h:mm:ss で書いてある前提）。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dt.datetime):
        value = value.time()
    if isinstance(value, dt.time):
        total = value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1_000_000
        return round(total) % SECONDS_PER_DAY
    if isinstance(value, dt.timedelta):
        return round(value.total_seconds()) % SECONDS_PER_DAY
    if isinstance(value, (int, float)):
        return round((value % 1) * SECONDS_PER_DAY) % SECONDS_PER_DAY
    if isinstance(value, str):
        return seconds_of_text(value)
    return None


def value_key(value) -> str:
    """特殊な列の値をそろえる。前後の空白を無視し、数値なら 1 と 1.0 を同じにする。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        try:
            number = float(text)
        except ValueError:
            return text
        if "_" in text or not math.isfinite(number):
            return text
    return str(int(number)) if number.is_integer() else repr(number)


def time_text(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}"


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _name_of(value) -> str:
    """列名のセルの値を文字にする（数値の列名なら 12.0 ではなく 12）。"""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def load_pattern(path: Path, settings: PatternSettings) -> ImportedPattern:
    """xlsm から列名と時刻を読む。読めなければ PatternError。"""
    path = Path(path)
    if path.suffix.lower() != PATTERN_SUFFIX:
        raise PatternError(f"{path.name} は xlsm ではありません。")
    time_at = parse_cell(settings.time_cell)
    column_at = parse_cell(settings.column_cell)
    if time_at is None or column_at is None:
        raise PatternError(check_cell(settings.time_cell) or check_cell(settings.column_cell) or "")

    from openpyxl import load_workbook  # 起動を速くするため、使うときに読む

    try:
        # 数式のセルは、Excel が最後に保存したときの計算結果を読む。
        book = load_workbook(path, read_only=True, data_only=True, keep_vba=False)
    except Exception as error:  # 壊れたファイルなど、理由はそのまま見せる
        raise PatternError(f"{path.name} を開けませんでした: {error}") from error
    try:
        if settings.sheet:
            if settings.sheet not in book.sheetnames:
                raise PatternError(
                    f"{path.name} にシート「{settings.sheet}」がありません"
                    f"（あるシート: {'、'.join(book.sheetnames)}）。"
                )
            sheet = book[settings.sheet]
        else:
            sheet = book.worksheets[0]
        return _read_sheet(path, sheet, time_at, column_at, {s.column for s in settings.special})
    finally:
        book.close()


def _read_sheet(
    path: Path, sheet, time_at: tuple[int, int], column_at: tuple[int, int], special: set[str]
) -> ImportedPattern:
    time_row, time_column = time_at
    name_row, name_column = column_at
    warnings: list[str] = []

    # 時刻: 先頭のセルから下へ、最初の空欄の手前まで。
    times: list[int] = []
    time_rows: list[int] = []
    for offset, (value,) in enumerate(
        sheet.iter_rows(min_row=time_row, min_col=time_column, max_col=time_column, values_only=True)
    ):
        if _blank(value):
            break
        seconds = seconds_of_cell(value)
        if seconds is None:
            warnings.append(f"{cell_name(time_row + offset, time_column)} の「{value}」は時刻として読めないので飛ばしました。")
            continue
        times.append(seconds)
        time_rows.append(time_row + offset)

    # 列名: 先頭のセルから右へ、最初の空欄の手前まで。
    names: list[str] = []
    for row in sheet.iter_rows(min_row=name_row, max_row=name_row, min_col=name_column, values_only=True):
        for value in row:
            if _blank(value):
                break
            names.append(_name_of(value))
        break

    if not names:
        raise PatternError(f"{path.name} の {cell_name(name_row, name_column)} から右に列名がありません。")
    if not time_rows:
        raise PatternError(f"{path.name} の {cell_name(time_row, time_column)} から下に時刻がありません。")

    # 時刻の行の範囲に値が 1 つ以上ある列だけ取り出す（特殊な列は優先列に入れない）。
    # 値は時刻ごとに覚える（特殊な列の色に使う）。
    time_of_row = dict(zip(time_rows, times))
    values: dict[str, dict[int, str]] = {}
    for offset, row in enumerate(
        sheet.iter_rows(
            min_row=time_rows[0],
            max_row=time_rows[-1],
            min_col=name_column,
            max_col=name_column + len(names) - 1,
            values_only=True,
        )
    ):
        time = time_of_row.get(time_rows[0] + offset)
        if time is None:  # 時刻として読めなかった行
            continue
        for name, value in zip(names, row):
            if not _blank(value):
                values.setdefault(name, {}).setdefault(time, value_key(value))
    columns = [name for name in names if name in values and name not in special]
    return ImportedPattern(path, columns, times, warnings, values)


def pattern_rows(data: TableData, time_column: int | None, times) -> dict[int, int]:
    """時刻の列の値（の時・分・秒）が times のどれかに当てはまる行（元の行番号）→ その時刻（秒）。"""
    if time_column is None or not times or time_column >= data.column_count:
        return {}
    return {
        i: seconds
        for i, row in enumerate(data.rows)
        if (seconds := seconds_of_text(row[time_column])) is not None and seconds in times
    }
