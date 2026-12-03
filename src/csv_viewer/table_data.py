"""表データの保持と、フィルタ・列の並びの計算（Qt に依存しない部分）。"""

from __future__ import annotations

import gc
import re
from collections.abc import Iterable
from contextlib import contextmanager
from itertools import compress, repeat
from operator import itemgetter, ne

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
        # 列番号 → 上の行から変わったかの印（計算した列だけ）。行ごとに 1 バイトで、1 なら変わった。
        # 行番号の集まりで持つと、値がよく変わる列ではセル 1 つに数十バイト使うので、印で持つ。
        self._changes: dict[int, bytes] = {}
        self._all_changes: list[bytes] | None = None

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def column_index(self, name: str) -> int | None:
        return find_column(self.columns, name)

    def is_numeric(self, column: int) -> bool:
        """空欄以外の値がすべて数値として読める列なら True（空欄だけの列は False）。"""
        cached = self._numeric.get(column)
        if cached is None:
            cached = _all_numbers(set(map(itemgetter(column), self.rows)))
            self._numeric[column] = cached
        return cached

    # ---- 変化フィルタ ----

    def column_change(self, column: int) -> bytes:
        """列 column の、行ごとの「すぐ上の行から値が変わったか」の印（元の行番号の位置が 1 なら変わった）。

        先頭の行は 0。比べる列だけを計算するよう、列ごとに計算して覚える。
        """
        found = self._changes.get(column)
        if found is None:
            found = _changed_flags(list(map(itemgetter(column), self.rows)))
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
                    self._changes[column] = _changed_flags(values)

    def precompute_changes(self, progress=None, cancelled=None) -> bool:
        """比べることのある列（固定列以外）の変化を先に計算しておく。中止されたら False。

        全部つなげた表を裏で読むときに使い、変化フィルタをオンにしたときに待たないようにする。
        progress(計算し終えた列の数) と cancelled() は列ごとに呼ぶ。
        """
        if len(self.rows) < 2:
            return True
        with _gc_paused():
            for column, values in enumerate(zip(*self.rows)):
                if column >= self.column_count:
                    break
                if cancelled is not None and cancelled():
                    return False
                if column >= FIXED_COLUMN_COUNT and column not in self._changes:
                    self._changes[column] = _changed_flags(values)
                if progress is not None:
                    progress(column + 1)
        return True

    def column_changes(self) -> list[bytes]:
        """全部の列の column_change（変化率の自動検出で使う）。"""
        if self._all_changes is None:
            changes: list[bytes] = [bytes(len(self.rows))] * self.column_count
            if len(self.rows) > 1:
                with _gc_paused():
                    for column, values in enumerate(zip(*self.rows)):  # まとめて列にする方が速い
                        if column >= self.column_count:
                            break
                        if column not in self._changes:
                            self._changes[column] = _changed_flags(values)
                        changes[column] = self._changes[column]
            self._all_changes = changes
        return self._all_changes

    def change_rate(self, column: int) -> float:
        """2 行目以降のうち、上の行から値が変わった行の割合（0〜1）。"""
        if len(self.rows) < 2:
            return 0.0
        return self.column_change(column).count(1) / (len(self.rows) - 1)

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
        count = len(self.rows)
        if not count:
            return []
        columns = list(columns)
        self._compute_changes(columns)
        combined = 0  # 印を大きな整数にして OR する（C の速さ）
        for column in columns:
            combined |= int.from_bytes(self.column_change(column), "little")
        mask = list(map(bool, combined.to_bytes(count, "little")))
        mask[0] = True
        return mask

    def row_order(self, change_columns: list[int] | None = None) -> list[int]:
        """表示する行（元の行番号）を、ファイルの順のまま返す。

        change_columns を渡すと、その列のどれかが上の行から変わった行（と先頭の行）だけにする。
        比べる相手はファイルの中ですぐ上の行。
        """
        if change_columns is None:
            return list(range(len(self.rows)))
        return list(compress(range(len(self.rows)), self.changed_rows(change_columns)))


def _all_numbers(values: set[str]) -> bool:
    """空欄以外の値がすべて to_number で読めるか（空欄しかなければ False）。値の種類ごとに 1 回だけ見る。"""
    values = {value for value in values if value.strip()}
    if not values:
        return False
    if _plain_numbers(list(values)) is not None:
        return True  # float() で全部読めた（C の速さ）
    return all(to_number(value) is not None for value in values)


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


# 上の行と文字列が違う行がこの割合より多い列は、候補を絞らずに列全体を数値にして比べる方が速い。
_FEW_CANDIDATES = 0.05
_SAMPLE_ROWS = 2000  # 先にこの行数だけ見て、変化が多い列はすぐ列全体のやり方にする


def changed_positions(flags: bytes) -> frozenset[int]:
    """変化の印から、変わった行の番号の集まりにする。"""
    return frozenset(compress(range(len(flags)), flags))


def _flags_at(count: int, positions) -> bytes:
    flags = bytearray(count)
    for position in positions:
        flags[position] = 1
    return bytes(flags)


def _changed_flags(values) -> bytes:
    """行ごとに、すぐ上と same_value でなければ 1 の印（先頭は 0）。

    行数×列数ぶん回るので、1 セルずつの Python の処理を避け、map で C の速さで回す。
    まず文字列で比べる（同じ文字列なら同じ値）。文字列が違う行が少なければ、その行と上の行だけを
    数値に直して比べる。多ければ列全体を数値に直して比べる。
    """
    count = len(values)
    if count < 2:
        return bytes(count)
    if not isinstance(values, (list, tuple)):
        values = list(values)
    limit = count * _FEW_CANDIDATES
    if count > _SAMPLE_ROWS * 2:
        sample = sum(map(ne, values[1:_SAMPLE_ROWS + 1], values[:_SAMPLE_ROWS]))
        if sample > _SAMPLE_ROWS * _FEW_CANDIDATES:
            return _changed_flags_all(values)
    candidates = list(compress(range(1, count), map(ne, values[1:], values[:-1])))
    if not candidates:
        return bytes(count)
    if len(candidates) > limit:
        return _changed_flags_all(values)
    before = list(map(values.__getitem__, map((-1).__add__, candidates)))
    after = list(map(values.__getitem__, candidates))
    keys_of = _keys_of(set(before).union(after))
    if keys_of is None:
        return _changed_flags_slow(values)
    get = keys_of.__getitem__
    return _flags_at(count, compress(candidates, map(ne, map(get, after), map(get, before))))


def _changed_flags_all(values) -> bytes:
    """列全体を比べるための値に直して比べる。"""
    keys = _plain_numbers(values)  # 1. 列の全部が数値なら、数値にして比べる。
    if keys is None:
        # 2. そうでなければ、値の種類ごとに数値にし（数値でなければ文字列のまま）、それで比べる。
        keys_of = _keys_of(set(values))
        if keys_of is None:
            return _changed_flags_slow(values)
        keys = list(map(keys_of.__getitem__, values))
    return b"\0" + bytes(map(ne, keys[1:], keys[:-1]))


def _keys_of(values: set[str]) -> dict | None:
    """値 → 比べるための値（数値なら float、そうでなければ文字列のまま）。

    全角数字どうしは same_value の近道で数値として比べないので、全角数字があれば None（1 行ずつ比べる）。
    """
    unique = list(values)
    if not "".join(compress(unique, map(str.isdigit, unique))).isascii():
        return None
    cleaned = list(map(str.replace, unique, repeat(","), repeat("")))
    is_number = list(map(_NUMBER_PATTERN.fullmatch, cleaned))
    keys_of = dict(zip(unique, unique))
    keys_of.update(zip(compress(unique, is_number), map(float, compress(cleaned, is_number))))
    return keys_of


def _changed_flags_slow(values) -> bytes:
    return _flags_at(
        len(values),
        (
            i
            for i in range(1, len(values))
            if values[i] != values[i - 1] and not same_value(values[i], values[i - 1])
        ),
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
