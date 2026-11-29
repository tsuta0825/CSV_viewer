"""表データの保持と、ソート・フィルタ・列の並びの計算（Qt に依存しない部分）。"""

from __future__ import annotations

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
        self._sorted: dict[tuple[int, bool], list[int]] = {}
        self._search_text: list[str] | None = None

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

    def sorted_order(self, column: int, descending: bool) -> list[int]:
        """column で並べた行番号のリスト。空欄は昇順・降順どちらでも末尾に置く。"""
        key = (column, descending)
        cached = self._sorted.get(key)
        if cached is None:
            rows = self.rows
            filled = [i for i in range(len(rows)) if not is_blank(rows[i][column])]
            blank = [i for i in range(len(rows)) if is_blank(rows[i][column])]
            if self.is_numeric(column):
                values = {i: to_number(rows[i][column]) for i in filled}
                filled.sort(key=values.__getitem__, reverse=descending)
            else:
                filled.sort(key=lambda i: rows[i][column], reverse=descending)
            cached = filled + blank
            self._sorted[key] = cached
        return cached

    def matching_rows(self, text: str) -> list[bool]:
        """どこかの列に text を含む行なら True。大文字と小文字は区別しない。"""
        if self._search_text is None:
            self._search_text = ["\x1f".join(row).casefold() for row in self.rows]
        needle = text.casefold()
        return [needle in line for line in self._search_text]

    def row_order(self, sort_column: int | None, descending: bool, filter_text: str) -> list[int]:
        if sort_column is not None and sort_column < self.column_count:
            base = self.sorted_order(sort_column, descending)
        else:
            base = range(len(self.rows))
        if not filter_text:
            return list(base)
        mask = self.matching_rows(filter_text)
        return [i for i in base if mask[i]]


def compute_column_order(columns: list[str], priority: list[str]) -> list[int]:
    """表示する列の並び（元の列番号のリスト）を返す。

    並びは [最初の 3 列（固定）] [優先列（priority の順）] [残りの列（元の順）]。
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
    rest = [i for i in range(len(columns)) if i not in used]
    return fixed + prioritized + rest


def _quote_tsv(cell: str) -> str:
    if any(ch in cell for ch in '\t\n\r"'):
        return '"' + cell.replace('"', '""') + '"'
    return cell


def to_tsv(rows: list[list[str]]) -> str:
    """Excel にそのまま貼り付けられるタブ区切りの文字列にする。"""
    return "\r\n".join("\t".join(_quote_tsv(cell) for cell in row) for row in rows)
