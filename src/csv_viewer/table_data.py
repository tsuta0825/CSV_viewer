"""表データの保持と、フィルタ・列の並びの計算（Qt に依存しない部分）。"""

from __future__ import annotations

import gc
import re
from collections.abc import Iterable
from contextlib import contextmanager
from itertools import compress, repeat
from operator import ne

FIXED_COLUMN_COUNT = 3


def default_column_name(index: int) -> str:
    return f"列{index + 1}"


def clean_header(header: list[str], column_count: int) -> list[str]:
    """ヘッダー行から列名を作る。列名はそのまま（前後の空白も残す）。空欄や足りない分は「列N」。"""
    names = []
    for i in range(column_count):
        name = header[i] if i < len(header) else ""
        names.append(name if name.strip() else default_column_name(i))
    return names


def find_column(columns: list[str], name: str) -> int | None:
    """列名 name の列番号。すべての機能で同じルールで探す。

    完全一致だけ（大文字小文字・前後の空白が違えば別の列）。
    同じ名前の列が 2 つ以上なら左の列。見つからなければ None。
    """
    try:
        return columns.index(name)
    except ValueError:
        return None


def show_column_name(name: str) -> str:
    """画面に出す列名。前後に空白があれば見えるように引用符で囲む。"""
    return f'"{name}"' if name != name.strip() else name


def find_columns(columns: list[str], names) -> set[int]:
    """names のそれぞれを find_column で探した列番号の集まり（見つからない名前は無視）。"""
    found = set()
    for name in names:
        index = find_column(columns, name)
        if index is not None:
            found.add(index)
    return found


def duplicate_name_warning(columns: list[str]) -> str | None:
    """まったく同じ名前の列が 2 つ以上あれば警告の文。"""
    seen: set[str] = set()
    same: list[str] = []
    for name in columns:
        if name in seen and name not in same:
            same.append(name)
        seen.add(name)
    if not same:
        return None
    return "同じ名前の列があります（左の列を使います）: " + "、".join(
        show_column_name(n) for n in same
    )


def to_number(text: str) -> float | None:
    """数値として読めれば float を返す。'1,234' のような桁区切りも数値として扱う。"""
    value = text.strip().replace(",", "")
    if not value or "_" in value or not any(ch.isdigit() for ch in value):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def is_blank(text: str) -> bool:
    return not text.strip()


def same_value(a: str, b: str) -> bool:
    """変化フィルタで「同じ値」とみなすか。文字列が同じか、どちらも数値として読めて等しい。

    '1,000' と '1000'、'1.0' と '1' は同じ。空欄と値、空欄と '0' は違う。
    """
    if a == b:
        return True
    # よくある「0 で始まらない整数どうし」は、文字列が違えば数値も違う（to_number より速い）。
    if a.isdigit() and b.isdigit() and a[0] != "0" and b[0] != "0":
        return False
    number = to_number(a)
    return number is not None and number == to_number(b)


@contextmanager
def _gc_paused():
    """大量の小さなリストを作る間は、ごみ集めを止める（止めないと 2〜3 割遅い）。"""
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


_BATCH_COLUMNS = 8  # これより多くの列の変化をまとめて計算するときは zip で列にする


class TableData:
    """1 ファイル分の表。1 行目は常にヘッダー（列名）として扱う。"""

    def __init__(self, raw_rows: list[list[str]], column_count: int):
        self.column_count = column_count
        header = raw_rows[0] if raw_rows else []
        self.rows = raw_rows[1:]
        # 列名はそのまま。空欄の列や、ヘッダーより列が多い行の分は「列N」と呼ぶ。
        self.columns = clean_header(header, column_count)
        self._numeric: dict[int, bool] = {}
        self._changes: dict[int, frozenset[int]] = {}  # 列番号 → 上の行から変わった行（計算した列だけ）
        self._all_changes: list[frozenset[int]] | None = None

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def column_index(self, name: str) -> int | None:
        return find_column(self.columns, name)

    def is_numeric(self, column: int) -> bool:
        """空欄以外の値がすべて数値として読める列なら True（空欄だけの列は False）。"""
        cached = self._numeric.get(column)
        if cached is None:
            seen_value = False
            cached = True
            for row in self.rows:
                cell = row[column]
                if is_blank(cell):
                    continue
                seen_value = True
                if to_number(cell) is None:
                    cached = False
                    break
            cached = cached and seen_value
            self._numeric[column] = cached
        return cached

    # ---- 変化フィルタ ----

    def column_change(self, column: int) -> frozenset[int]:
        """列 column の、すぐ上の行から値が変わった行（元の行番号）。先頭の行は含まない。

        比べる列だけを計算するよう、列ごとに計算して覚える。
        """
        found = self._changes.get(column)
        if found is None:
            found = _changed_indexes([row[column] for row in self.rows])
            self._changes[column] = found
        return found

    def _compute_changes(self, columns: list[int]) -> None:
        """まだ計算していない列が多ければ、zip でまとめて列にして計算する（1 列ずつ取り出すより速い）。"""
        missing = {column for column in columns if column not in self._changes}
        if len(missing) < _BATCH_COLUMNS or len(self.rows) < 2:
            return
        with _gc_paused():
            for column, values in enumerate(zip(*self.rows)):
                if column in missing:
                    self._changes[column] = _changed_indexes(values)

    def column_changes(self) -> list[frozenset[int]]:
        """全部の列の column_change（変化率の自動検出で使う）。"""
        if self._all_changes is None:
            changes: list[frozenset[int]] = [frozenset()] * self.column_count
            if len(self.rows) > 1:
                with _gc_paused():
                    for column, values in enumerate(zip(*self.rows)):  # まとめて列にする方が速い
                        if column >= self.column_count:
                            break
                        if column not in self._changes:
                            self._changes[column] = _changed_indexes(values)
                        changes[column] = self._changes[column]
            self._all_changes = changes
        return self._all_changes

    def change_rate(self, column: int) -> float:
        """2 行目以降のうち、上の行から値が変わった行の割合（0〜1）。"""
        if len(self.rows) < 2:
            return 0.0
        return len(self.column_change(column)) / (len(self.rows) - 1)

    def compared_columns(self, excluded: Iterable[str]) -> list[int]:
        """変化を比べる列（元の列番号）。固定列と、除外リストの列名の列は比べない。"""
        excluded_columns = find_columns(self.columns, excluded)
        return [
            i
            for i in range(min(FIXED_COLUMN_COUNT, self.column_count), self.column_count)
            if i not in excluded_columns
        ]

    def changed_rows(self, columns: Iterable[int]) -> list[bool]:
        """columns のどれかが上の行から変わった行なら True。先頭の行はいつも True。"""
        mask = [False] * len(self.rows)
        if mask:
            mask[0] = True
        columns = list(columns)
        self._compute_changes(columns)
        for row in set().union(*(self.column_change(column) for column in columns)):
            mask[row] = True
        return mask

    def row_order(self, change_columns: list[int] | None = None) -> list[int]:
        """表示する行（元の行番号）を、ファイルの順のまま返す。

        change_columns を渡すと、その列のどれかが上の行から変わった行（と先頭の行）だけにする。
        比べる相手はファイルの中ですぐ上の行。
        """
        if change_columns is None:
            return list(range(len(self.rows)))
        return [i for i, hit in enumerate(self.changed_rows(change_columns)) if hit]


def _plain_numbers(texts) -> list[float] | None:
    """全部が float() で読めて、to_number と同じ結果になるなら数値のリスト（C の速さで変換する）。

    , _ nan inf や全角数字を含むと決まりが違うので None。
    """
    joined = "".join(texts)
    if not joined.isascii() or any(mark in joined for mark in ",_nNiI"):
        return None
    try:
        return list(map(float, texts))
    except ValueError:
        return None


# float() が読める形（nan・inf・_ を除く）。to_number と同じく , は先に取り除いてから当てはめる。
_NUMBER_PATTERN = re.compile(r"\s*[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?\s*")


def _changed_indexes(values) -> frozenset[int]:
    """すぐ上と same_value でない値の位置（先頭は含まない）。

    行数×列数ぶん回るので、1 セルずつの Python の処理を避け、map で C の速さで回す。
    1. 列の全部が数値なら、数値にして比べる。
    2. そうでなければ、値の種類ごとに数値にし（数値でなければ文字列のまま）、それで比べる。
    """
    count = len(values)
    if count < 2:
        return frozenset()
    keys = _plain_numbers(values)
    if keys is None:
        unique = list(set(values))
        if not "".join(compress(unique, map(str.isdigit, unique))).isascii():
            # 全角数字どうしは same_value の近道で数値として比べないので、1 行ずつ比べる。
            return _changed_indexes_slow(values)
        cleaned = list(map(str.replace, unique, repeat(","), repeat("")))
        is_number = list(map(_NUMBER_PATTERN.fullmatch, cleaned))
        keys_of = dict(zip(unique, unique))  # 数値でなければ文字列のまま比べる
        keys_of.update(zip(compress(unique, is_number), map(float, compress(cleaned, is_number))))
        keys = list(map(keys_of.__getitem__, values))
    return frozenset(compress(range(1, count), map(ne, keys[1:], keys[:-1])))


def _changed_indexes_slow(values) -> frozenset[int]:
    return frozenset(
        i
        for i in range(1, len(values))
        if values[i] != values[i - 1] and not same_value(values[i], values[i - 1])
    )


def compute_column_order(
    columns: list[str], priority: list[str], only_priority: bool = False
) -> list[int]:
    """表示する列の並び（元の列番号のリスト）を返す。

    並びは [最初の 3 列（固定）] [優先列（priority の順）] [残りの列（元の順）]。
    only_priority なら残りの列は並べない（固定列と優先列だけ）。
    priority に固定列の名前や存在しない名前があっても無視する。
    """
    fixed = list(range(min(FIXED_COLUMN_COUNT, len(columns))))
    used = set(fixed)
    prioritized = []
    for name in priority:
        index = find_column(columns, name)
        if index is None:
            continue
        if index not in used:
            prioritized.append(index)
            used.add(index)
    if only_priority:
        return fixed + prioritized
    rest = [i for i in range(len(columns)) if i not in used]
    return fixed + prioritized + rest


def _quote_tsv(cell: str) -> str:
    if any(ch in cell for ch in '\t\n\r"'):
        return '"' + cell.replace('"', '""') + '"'
    return cell


def to_tsv(rows: list[list[str]]) -> str:
    """Excel にそのまま貼り付けられるタブ区切りの文字列にする。"""
    return "\r\n".join("\t".join(_quote_tsv(cell) for cell in row) for row in rows)
