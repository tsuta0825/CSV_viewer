"""列の日本語名：C のソースから読み取る・覚える・CSV に書き出す（Qt に依存しない部分）。

C のソースでは、次のような構造体の配列から「列名」と「日本語名」を拾う。

    ValueInfo OutputWrapper[] = {
        {AAA, BBB, CCC, DDD, EEE, FFF, GGG, "列名", "日本語名", ...},
        ...
    };

型名・配列名・何番目の要素を使うかは設定（csv_viewer.ini）で変えられる。
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .loader import decode_bytes

DEFAULT_STRUCT_TYPE = "ValueInfo"
DEFAULT_ARRAY_NAME = "OutputWrapper"
DEFAULT_COLUMN_FIELD = 8  # 1 始まり
DEFAULT_JAPANESE_FIELD = 9

_STRING_LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'", "0": "\0"}


@dataclass
class CSourceSpec:
    """C のソースのどこから名前を拾うか。"""

    struct_type: str = DEFAULT_STRUCT_TYPE
    array_name: str = DEFAULT_ARRAY_NAME
    column_field: int = DEFAULT_COLUMN_FIELD  # 列名が要素の何番目か（1 始まり）
    japanese_field: int = DEFAULT_JAPANESE_FIELD  # 日本語名が要素の何番目か（1 始まり）


@dataclass
class ColumnNames:
    """列名 → 日本語名。並びは読み込んだファイルの順。"""

    entries: list[tuple[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._rebuild()

    def _rebuild(self) -> None:
        self._exact: dict[str, str] = {}
        self._folded: dict[str, str] = {}
        for column, japanese in self.entries:
            column = column.strip()
            self._exact.setdefault(column, japanese)  # 同じ列名は最初のものを使う
            self._folded.setdefault(column.casefold(), japanese)

    def __len__(self) -> int:
        return len(self.entries)

    def __bool__(self) -> bool:
        return bool(self.entries)

    def lookup(self, column: str) -> str:
        """日本語名。前後の空白は無視し、完全一致 → 大文字小文字を区別しない一致の順に探す。なければ空文字。"""
        column = column.strip()
        found = self._exact.get(column)
        if found is None:
            found = self._folded.get(column.casefold(), "")
        return found

    def as_dict(self) -> dict[str, str]:
        return dict(self._exact)


# ---- C のソースを読む ----


def strip_comments(text: str) -> str:
    """// と /* */ のコメントを空白にする（文字列・文字定数の中はそのまま）。"""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            j = i + 1
            while j < n and text[j] != ch and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
            out.append("\n" * text.count("\n", i, end) or " ")  # 行番号がずれないように
            i = end
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _skip_string(text: str, i: int) -> int:
    """text[i] が引用符のとき、その文字列・文字定数の直後の位置を返す。"""
    quote = text[i]
    j = i + 1
    while j < len(text) and text[j] != quote:
        j += 2 if text[j] == "\\" else 1
    return j + 1


def _matching_brace(text: str, start: int) -> int:
    """text[start] の '{' に対応する '}' の位置。"""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch in "\"'":
            i = _skip_string(text, i)
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("配列の { に対応する } が見つかりません")


def split_top_level(text: str) -> list[str]:
    """カンマで区切る。() {} [] の中と文字列の中のカンマでは区切らない。"""
    parts: list[str] = []
    depth = 0
    start = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in "\"'":
            i = _skip_string(text, i)
            continue
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
        i += 1
    last = text[start:].strip()
    if last:
        parts.append(last)
    return parts


def unescape(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), m.group(1)), value)


def string_value(field_text: str) -> str | None:
    """要素が "..." の文字列ならその中身、そうでなければ None。"""
    match = _STRING_LITERAL.fullmatch(field_text.strip())
    return unescape(match.group(1)) if match else None


def find_array_body(text: str, spec: CSourceSpec) -> str:
    """配列の初期化子（一番外側の { } の中身）を返す。"""
    pattern = re.compile(
        rf"\b{re.escape(spec.struct_type)}\s+{re.escape(spec.array_name)}\s*"
        r"\[[^\]]*\]\s*=\s*\{"
    )
    match = pattern.search(text)
    if match is None:
        raise ValueError(
            f"「{spec.struct_type} {spec.array_name}[] = {{ ... }}」の形の配列が見つかりません"
        )
    start = match.end() - 1
    return text[start + 1 : _matching_brace(text, start)]


def parse_c_source(text: str, spec: CSourceSpec | None = None) -> list[tuple[str, str]]:
    """C のソースから (列名, 日本語名) の一覧を作る。列名や日本語名が文字列でない要素は読み飛ばす。"""
    spec = spec or CSourceSpec()
    if spec.column_field < 1 or spec.japanese_field < 1:
        raise ValueError("何番目の要素かは 1 以上で指定してください")
    body = find_array_body(strip_comments(text), spec)
    entries: list[tuple[str, str]] = []
    for element in split_top_level(body):
        if not (element.startswith("{") and element.endswith("}")):
            continue
        fields = split_top_level(element[1:-1])
        if len(fields) < max(spec.column_field, spec.japanese_field):
            continue
        column = string_value(fields[spec.column_field - 1])
        japanese = string_value(fields[spec.japanese_field - 1])
        if column is not None and japanese is not None and column.strip():
            entries.append((column, japanese))
    if not entries:
        raise ValueError(
            f"配列 {spec.array_name} の中に、{spec.column_field} 番目と {spec.japanese_field} 番目が"
            " \"...\" の文字列になっている要素がありません"
        )
    return entries


def load_c_source(path: Path, spec: CSourceSpec | None = None) -> list[tuple[str, str]]:
    """ファイルを読み、文字コードは UTF-8 → Shift_JIS の順に判定する。読めなければ ValueError。"""
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        raise ValueError(f"ファイルを開けません: {error}") from error
    text, _encoding, _warnings = decode_bytes(data)
    return parse_c_source(text, spec)


# ---- 保存・インポート／エクスポート ----


def names_to_json(entries: list[tuple[str, str]]) -> str:
    return json.dumps([[c, j] for c, j in entries], ensure_ascii=False)


def names_from_json(text: str) -> list[tuple[str, str]]:
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(value, list):
        return []
    return [
        (str(item[0]), str(item[1]))
        for item in value
        if isinstance(item, list) and len(item) >= 2 and str(item[0]).strip()
    ]


CSV_HEADER = ["列名", "日本語名"]


def names_to_csv(entries: list[tuple[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    writer.writerows(entries)
    return buffer.getvalue()


def names_from_csv(text: str) -> list[tuple[str, str]]:
    """1 列目が列名、2 列目が日本語名。1 行目が見出し（列名,日本語名）なら読み飛ばす。"""
    rows = list(csv.reader(io.StringIO(text)))
    if rows and [c.strip() for c in rows[0][:2]] == CSV_HEADER:
        rows = rows[1:]
    entries = [
        (row[0].strip(), row[1].strip() if len(row) > 1 else "")
        for row in rows
        if row and row[0].strip()
    ]
    if not entries:
        raise ValueError("列名と日本語名の行がありません")
    return entries


def load_names_csv(path: Path) -> list[tuple[str, str]]:
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        raise ValueError(f"ファイルを開けません: {error}") from error
    text, _encoding, _warnings = decode_bytes(data)
    return names_from_csv(text)


def save_names_csv(path: Path, entries: list[tuple[str, str]]) -> None:
    """Excel で文字化けしないよう BOM 付き UTF-8 で書く。"""
    Path(path).write_text(names_to_csv(entries), encoding="utf-8-sig", newline="")


def diff_counts(
    old: list[tuple[str, str]], new: list[tuple[str, str]]
) -> tuple[int, int, int]:
    """入れ替えたときの (追加, 変更, 削除) の件数。"""
    before = ColumnNames(list(old)).as_dict()
    after = ColumnNames(list(new)).as_dict()
    added = sum(1 for c in after if c not in before)
    changed = sum(1 for c in after if c in before and before[c] != after[c])
    removed = sum(1 for c in before if c not in after)
    return added, changed, removed
