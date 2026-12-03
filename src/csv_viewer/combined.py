"""全ファイルを番号の順に縦につなげて 1 つの表にする（Qt に依存しない部分）。

列は全ファイルの列を合わせ、初めて出てきた順に並べる（同じ名前の列が 1 つのファイルに
2 つあれば、2 つ目は別の列として足す）。その列がないファイルの行のセルは空欄で、
CombinedTable.parts の present で「そのファイルにある列」を覚えておく（画面では灰色にする）。
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Iterator, MutableMapping
from dataclasses import dataclass, field

from .loader import DELIMITER_NAMES, CsvFileEntry, LoadResult, load_csv
from .table_data import TableData, clean_header, duplicate_name_warning


@dataclass
class CombinedPart:
    """つなげた表の中の 1 ファイル分。"""

    entry: CsvFileEntry
    start: int  # つなげた表での先頭の行番号
    row_count: int
    # そのファイルにある列（つなげた表の列番号）。全部の列があれば None。
    present: frozenset[int] | None = None


@dataclass
class CombinedTable:
    data: TableData
    parts: list[CombinedPart]
    warnings: list[str] = field(default_factory=list)
    encoding: str = ""
    delimiter: str = ""

    @property
    def cell_count(self) -> int:
        return self.data.row_count * self.data.column_count

    def part_index(self, row: int) -> int:
        """つなげた表の行番号 row がどのファイルの行か（parts の番号）。"""
        return max(0, bisect_right([part.start for part in self.parts], row) - 1)


class TooLarge(Exception):
    """つなげるとメモリの上限を超える。"""


def _union_columns(columns_per_file: list[list[str]]) -> tuple[list[str], list[list[int]]]:
    """全ファイルの列を初めて出てきた順に合わせる。戻り値は (列名, ファイルごとの列番号の対応)。"""
    names: list[str] = []
    found: dict[tuple[str, int], int] = {}
    mappings: list[list[int]] = []
    for columns in columns_per_file:
        seen: Counter[str] = Counter()
        mapping = []
        for name in columns:
            key = (name, seen[name])  # 同じ名前の 2 つ目は別の列
            seen[name] += 1
            if key not in found:
                found[key] = len(names)
                names.append(name)
            mapping.append(found[key])
        mappings.append(mapping)
    return names, mappings


def _summary(values: list[str], names: dict[str, str] | None = None) -> str:
    """ファイルごとの文字コード・区切り文字のまとめ。全部同じならその 1 つ、違えば並べる。"""
    shown = [names.get(v, v) if names else v for v in values]
    unique = list(dict.fromkeys(shown))
    return unique[0] if len(unique) == 1 else "・".join(unique)


def combine_results(
    loaded: list[tuple[CsvFileEntry, LoadResult]],
    max_cells: int | None = None,
) -> CombinedTable:
    """読み込んだファイルを番号の順（loaded の順）につなげる。max_cells を超えるなら TooLarge。"""
    columns_per_file = []
    for _entry, result in loaded:
        header = result.rows[0] if result.rows else []
        columns_per_file.append(clean_header(header, result.column_count))
    names, mappings = _union_columns(columns_per_file)
    width = len(names)

    total_rows = sum(max(0, len(result.rows) - 1) for _entry, result in loaded)
    if max_cells is not None and total_rows * width > max_cells:
        raise TooLarge(total_rows * width)

    rows: list[list[str]] = []
    parts: list[CombinedPart] = []
    warnings: list[str] = []
    for (entry, result), mapping, columns in zip(loaded, mappings, columns_per_file):
        body = result.rows[1:]
        present = None if len(mapping) == width else frozenset(mapping)
        parts.append(CombinedPart(entry, len(rows), len(body), present))
        if mapping == list(range(width)):
            rows.extend(body)  # 列が同じならそのまま使う（コピーしない）
        elif mapping == list(range(len(mapping))):
            padding = [""] * (width - len(mapping))
            rows.extend(row + padding for row in body)
        else:
            for row in body:
                new = [""] * width
                for source, target in enumerate(mapping):
                    new[target] = row[source]
                rows.append(new)
        file_warnings = list(result.warnings)
        duplicate = duplicate_name_warning(columns)
        if duplicate:
            file_warnings.append(duplicate)
        warnings.extend(f"{entry.path.name}: {w}" for w in file_warnings)

    data = TableData([names] + rows, width)
    return CombinedTable(
        data,
        parts,
        warnings,
        encoding=_summary([r.encoding for _e, r in loaded if r.rows]) if loaded else "",
        delimiter=_summary([r.delimiter for _e, r in loaded if r.rows], DELIMITER_NAMES)
        if loaded
        else "",
    )


def load_and_combine(
    items: list[tuple[CsvFileEntry, LoadResult | None]],
    max_cells: int | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> CombinedTable | None:
    """まだ読んでいないファイルを読んでからつなげる。中止されたら None、上限を超えたら TooLarge。

    読みながら合計のセル数を数え、上限を超えた時点で残りを読まずにやめる。
    """
    loaded: list[tuple[CsvFileEntry, LoadResult]] = []
    cells = 0
    for done, (entry, result) in enumerate(items):
        if cancelled is not None and cancelled():
            return None
        if progress is not None:
            progress(done, len(items))
        if result is None:
            result = load_csv(entry.path)
        loaded.append((entry, result))
        cells += max(0, len(result.rows) - 1) * result.column_count
        if max_cells is not None and cells > max_cells:
            raise TooLarge(cells)
    if cancelled is not None and cancelled():
        return None
    if progress is not None:
        progress(len(items), len(items))
    return combine_results(loaded, max_cells)


class SplitColors(MutableMapping[int, str]):
    """つなげた表の行番号で、ファイルごとの手動の色（元の行番号 → 色）を読み書きする。

    色はファイルごとの dict に入るので、ファイルごとのタブと共有される。
    """

    def __init__(self, parts: list[CombinedPart], per_file: list[dict[int, str]]):
        self._starts = [part.start for part in parts]
        self._per_file = per_file

    def _locate(self, row: int) -> tuple[dict[int, str], int]:
        index = max(0, bisect_right(self._starts, row) - 1)
        return self._per_file[index], row - self._starts[index]

    def get(self, row, default=None):
        colors, local = self._locate(row)
        return colors.get(local, default)

    def __getitem__(self, row: int) -> str:
        colors, local = self._locate(row)
        return colors[local]

    def __setitem__(self, row: int, color: str) -> None:
        colors, local = self._locate(row)
        colors[local] = color

    def __delitem__(self, row: int) -> None:
        colors, local = self._locate(row)
        del colors[local]

    def __contains__(self, row) -> bool:
        colors, local = self._locate(row)
        return local in colors

    def __iter__(self) -> Iterator[int]:
        for start, colors in zip(self._starts, self._per_file):
            for local in list(colors):
                yield start + local

    def __len__(self) -> int:
        return sum(len(colors) for colors in self._per_file)

    def clear(self) -> None:
        for colors in self._per_file:
            colors.clear()

