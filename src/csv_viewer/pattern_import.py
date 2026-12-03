"""試験パターン（xlsm）の取り込み（Qt に依存しない部分）。

シートの決まった場所から時刻（標準 B12 から下）と列名（標準 D8 から右）を読み、
時刻の行の範囲に値が 1 つ以上ある列の列名と、すべての時刻を取り出す。
時刻は時・分・秒だけで比べる（日付は無視し、メインの CSV の秒より細かいところは切り捨てる）。
"""

from __future__ import annotations

import datetime as dt
import re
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
class PatternSettings:
    """試験パターンをどこから読むか、どの列の時刻と比べるか、何色で塗るか。"""

    sheet: str = ""  # 空欄ならいちばん左のシート
    time_cell: str = DEFAULT_TIME_CELL  # 時刻の先頭のセル（ここから下へ）
    column_cell: str = DEFAULT_COLUMN_CELL  # 列名の先頭のセル（ここから右へ）
    time_column: str = ""  # メインの CSV の時刻の列名。空欄なら補助 CSV のキー列と同じ列
    color: str = DEFAULT_PATTERN_COLOR


@dataclass
class ImportedPattern:
    path: Path
    columns: list[str]  # 値が 1 つ以上ある列の列名（シートの左からの順）
    times: list[int]  # 時刻（0 時からの秒）。シートの上からの順
    warnings: list[str] = field(default_factory=list)

    @property
    def time_set(self) -> frozenset[int]:
        return frozenset(self.times)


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
        return _read_sheet(path, sheet, time_at, column_at)
    finally:
        book.close()


def _read_sheet(path: Path, sheet, time_at: tuple[int, int], column_at: tuple[int, int]) -> ImportedPattern:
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

    # 時刻の行の範囲に値が 1 つ以上ある列だけ取り出す。
    used = [False] * len(names)
    for row in sheet.iter_rows(
        min_row=time_rows[0],
        max_row=time_rows[-1],
        min_col=name_column,
        max_col=name_column + len(names) - 1,
        values_only=True,
    ):
        for i, value in enumerate(row[: len(names)]):
            if not used[i] and not _blank(value):
                used[i] = True
    columns = [name for name, has_value in zip(names, used) if has_value]
    return ImportedPattern(path, columns, times, warnings)


def pattern_rows(data: TableData, time_column: int | None, times: frozenset[int]) -> frozenset[int]:
    """時刻の列の値（の時・分・秒）が times のどれかに当てはまる行（元の行番号）。"""
    if time_column is None or not times or time_column >= data.column_count:
        return frozenset()
    return frozenset(
        i
        for i, row in enumerate(data.rows)
        if (seconds := seconds_of_text(row[time_column])) is not None and seconds in times
    )
