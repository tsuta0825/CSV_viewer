"""表データの保持と、フィルタ・列の並びの計算（Qt に依存しない部分）。"""

from __future__ import annotations

from collections.abc import Iterable

FIXED_COLUMN_COUNT = 3


def default_column_name(index: int) -> str:
    return f"列{index + 1}"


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


class TableData:
    """1 ファイル分の表。1 行目は常にヘッダー（列名）として扱う。"""

    def __init__(self, raw_rows: list[list[str]], column_count: int):
        self.column_count = column_count
        header = raw_rows[0] if raw_rows else []
        self.rows = raw_rows[1:]
        # 列名が空欄の列や、ヘッダーより列が多い行の分は「列N」と呼ぶ。
        self.columns = [
            header[i] if i < len(header) and header[i].strip() else default_column_name(i)
            for i in range(column_count)
        ]
        self._numeric: dict[int, bool] = {}
        self._search_text: list[str] | None = None
        self._changes: list[frozenset[int]] | None = None

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def column_index(self, name: str) -> int | None:
        try:
            return self.columns.index(name)
        except ValueError:
            return None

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

    def matching_rows(self, text: str) -> list[bool]:
        """どこかの列に text を含む行なら True。大文字と小文字は区別しない。"""
        if self._search_text is None:
            self._search_text = ["\x1f".join(row).casefold() for row in self.rows]
        needle = text.casefold()
        return [needle in line for line in self._search_text]

    # ---- 変化フィルタ ----

    def column_changes(self) -> list[frozenset[int]]:
        """列ごとの、すぐ上の行から値が変わった行（元の行番号）の集まり。先頭の行は含まない。"""
        if self._changes is None:
            changes: list[frozenset[int]] = [frozenset()] * self.column_count
            if len(self.rows) > 1:
                for column, values in enumerate(zip(*self.rows)):
                    if column >= self.column_count:
                        break
                    changes[column] = frozenset(
                        i
                        for i in range(1, len(values))
                        if values[i] != values[i - 1] and not same_value(values[i], values[i - 1])
                    )
            self._changes = changes
        return self._changes

    def change_rate(self, column: int) -> float:
        """2 行目以降のうち、上の行から値が変わった行の割合（0〜1）。"""
        if len(self.rows) < 2:
            return 0.0
        return len(self.column_changes()[column]) / (len(self.rows) - 1)

    def compared_columns(self, excluded: Iterable[str]) -> list[int]:
        """変化を比べる列（元の列番号）。固定列と、除外リストの列名の列は比べない。"""
        excluded = set(excluded)
        return [
            i
            for i in range(min(FIXED_COLUMN_COUNT, self.column_count), self.column_count)
            if self.columns[i] not in excluded
        ]

    def changed_rows(self, columns: Iterable[int]) -> list[bool]:
        """columns のどれかが上の行から変わった行なら True。先頭の行はいつも True。"""
        mask = [False] * len(self.rows)
        if mask:
            mask[0] = True
        changes = self.column_changes()
        for column in columns:
            for row in changes[column]:
                mask[row] = True
        return mask

    def row_order(self, filter_text: str, change_columns: list[int] | None = None) -> list[int]:
        """表示する行（元の行番号）を、ファイルの順のまま返す。

        change_columns を渡すと、その列のどれかが上の行から変わった行（と先頭の行）だけにする。
        比べる相手はファイルの中ですぐ上の行で、文字のフィルタで隠れる行も含む。
        """
        keep = [True] * len(self.rows)
        if filter_text:
            keep = self.matching_rows(filter_text)
        if change_columns is not None:
            changed = self.changed_rows(change_columns)
            keep = [a and b for a, b in zip(keep, changed)]
        return [i for i, hit in enumerate(keep) if hit]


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
        try:
            index = columns.index(name)
        except ValueError:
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
