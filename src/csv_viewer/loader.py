"""フォルダ内の OC_数字.csv の検出と、CSV ファイルの読み込み。"""

from __future__ import annotations

import codecs
import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

FILE_PATTERN = re.compile(r"OC_(\d+)\.csv", re.IGNORECASE)
DELIMITERS = (",", "\t", ";")
DELIMITER_NAMES = {",": "カンマ", "\t": "タブ", ";": "セミコロン"}

# 1 セルが非常に長い CSV でも読めるようにする（既定は 128KB）。
csv.field_size_limit(2**31 - 1)

_SNIFF_CHARS = 64 * 1024
_SNIFF_LINES = 50


@dataclass(frozen=True)
class CsvFileEntry:
    number: int
    path: Path


def discover_files(folder: Path) -> list[CsvFileEntry]:
    """folder 直下の OC_数字.csv を番号の数値順で返す。サブフォルダは見ない。

    OC_1.csv と OC_01.csv のように同じ番号が複数あるときは、名前の短い方を使う。
    """
    try:
        children = sorted(folder.iterdir(), key=lambda p: (len(p.name), p.name))
    except OSError:
        return []
    found: dict[int, Path] = {}
    for path in children:
        match = FILE_PATTERN.fullmatch(path.name)
        if match and path.is_file():
            found.setdefault(int(match.group(1)), path)
    return [CsvFileEntry(number, found[number]) for number in sorted(found)]


@dataclass
class LoadResult:
    rows: list[list[str]]
    """全行（ヘッダー行も含む）。全行が column_count 列になるよう空欄で埋めてある。"""
    column_count: int
    encoding: str
    delimiter: str
    warnings: list[str] = field(default_factory=list)


def decode_bytes(data: bytes) -> tuple[str, str, list[str]]:
    """バイト列を文字列にする。戻り値は (文字列, 文字コード名, 警告)。"""
    if data.startswith(codecs.BOM_UTF8):
        candidates = [("utf-8", "UTF-8 (BOM付き)", data[len(codecs.BOM_UTF8):])]
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        candidates = [("utf-16", "UTF-16", data)]
    else:
        candidates = [("utf-8", "UTF-8", data), ("cp932", "Shift_JIS", data)]

    for codec, label, payload in candidates:
        try:
            return payload.decode(codec), label, []
        except UnicodeDecodeError:
            continue

    codec, label, payload = candidates[-1]
    warning = (
        f"文字コードを判定できませんでした。{label} として読み、"
        "読めない文字は「�」で表示しています。"
    )
    return payload.decode(codec, errors="replace"), label, [warning]


def detect_delimiter(text: str) -> str:
    """先頭の数十行を見て、列数が最もそろう区切り文字を選ぶ。判定できなければカンマ。"""
    sample = text[:_SNIFF_CHARS]
    if len(text) > _SNIFF_CHARS:
        cut = sample.rfind("\n")
        if cut > 0:
            sample = sample[:cut]

    best = ","
    best_score = (0.0, 0)
    for delimiter in DELIMITERS:
        try:
            reader = csv.reader(io.StringIO(sample, newline=""), delimiter=delimiter)
            counts = []
            for row in reader:
                if row:
                    counts.append(len(row))
                    if len(counts) >= _SNIFF_LINES:
                        break
        except csv.Error:
            continue
        if not counts:
            continue
        mode, mode_count = Counter(counts).most_common(1)[0]
        if mode < 2:
            continue
        score = (mode_count / len(counts), mode)
        if score > best_score:
            best, best_score = delimiter, score
    return best


def parse_text(text: str) -> tuple[list[list[str]], str, list[str]]:
    """CSV の文字列を行のリストにする。戻り値は (行, 区切り文字, 警告)。"""
    delimiter = detect_delimiter(text)
    warnings: list[str] = []
    rows: list[list[str]] = []
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            if row:  # 空行は飛ばす
                rows.append(row)
    except csv.Error as error:
        warnings.append(
            f"CSV の解析中にエラーが出たため、{len(rows) + 1:,} 行目以降は表示していません（{error}）。"
        )
    return rows, delimiter, warnings


def load_csv(path: Path) -> LoadResult:
    try:
        data = path.read_bytes()
    except OSError as error:
        return LoadResult([], 0, "-", ",", [f"ファイルを読み込めませんでした: {error}"])

    text, encoding, warnings = decode_bytes(data)
    rows, delimiter, parse_warnings = parse_text(text)
    warnings.extend(parse_warnings)

    column_count = max(map(len, rows), default=0)
    if rows:
        usual = Counter(map(len, rows)).most_common(1)[0][0]
        ragged = sum(1 for row in rows if len(row) != usual)
        if ragged:
            warnings.append(
                f"列数がほかの行と違う行が {ragged:,} 行あります。足りない列は空欄で表示しています。"
            )
        for row in rows:
            if len(row) < column_count:
                row.extend([""] * (column_count - len(row)))

    return LoadResult(rows, column_count, encoding, delimiter, warnings)
