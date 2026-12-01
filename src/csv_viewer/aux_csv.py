"""補助 CSV の差し込み（Qt に依存しない部分）。

補助 CSV は開いたフォルダの直下にある、設定で決めた名前のファイル。名前に # があれば
（例: event_#.csv）、当てはまるファイルを番号の順につなげて 1 つの補助 CSV として扱う。

メインの表の行の間に、補助の行をキーの値の順で差し込む。メインの表は並べ替えない
（もともとキーの順に並んでいる前提）。上から見て、キーが補助の行より大きくなる最初の
メインの行の手前に差し込む。キーが同じなら補助の行はメインの行の後ろ。

表示上の行・列の番号は、メインなら 0 以上、補助なら負の数（補助の j 番目は ~j）で表す。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .loader import check_file_pattern, discover_files, load_csv
from .table_data import default_column_name, to_number

DEFAULT_ROW_PREFIX = "補"


@dataclass(frozen=True)
class AuxSettings:
    file_name: str = ""
    main_key: str = ""  # メインのキー列名。空なら 1 列目
    aux_key: str = ""  # 補助のキー列名。空なら 1 列目
    header_prefix: str = ""  # 補助の列の見出しの頭に付ける文字
    row_prefix: str = DEFAULT_ROW_PREFIX  # 補助の行の行番号の頭に付ける文字
    hidden_columns: tuple[str, ...] = ()  # 表示しない補助の列名


def check_aux_file_name(name: str) -> str | None:
    """補助 CSV のファイル名がおかしければ理由を返す。空欄は「使わない」なので正しい。"""
    name = name.strip()
    if not name:
        return None
    if "#" in name:
        return check_file_pattern(name)
    if any(ch in name for ch in '\\/:*?"<>|'):
        return "ファイル名に使えない文字（\\ / : * ? \" < > |）が入っています"
    return None


@dataclass
class AuxTable:
    """つなげた補助 CSV。rows は columns と同じ数の列に空欄で埋めてある。"""

    columns: list[str]
    rows: list[list[str]]
    origins: list[tuple[str, int]]  # 行ごとの (ファイル名, そのファイルでの何件目。1 始まり)
    files: list[str]
    warnings: list[str] = field(default_factory=list)
    _search_text: list[str] | None = None

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def column_index(self, name: str) -> int | None:
        try:
            return self.columns.index(name)
        except ValueError:
            return None

    def matching_rows(self, text: str) -> list[bool]:
        """どこかの列に text を含む行なら True。大文字と小文字は区別しない。"""
        if self._search_text is None:
            self._search_text = ["\x1f".join(row).casefold() for row in self.rows]
        needle = text.casefold()
        return [needle in line for line in self._search_text]


def find_aux_files(folder: Path, file_name: str) -> list[Path]:
    """folder 直下の補助 CSV（# があれば番号の順に全部）。大文字小文字は区別しない。"""
    file_name = file_name.strip()
    if not file_name or check_aux_file_name(file_name):
        return []
    if "#" in file_name:
        return [entry.path for entry in discover_files(folder, file_name)]
    try:
        for path in folder.iterdir():
            if path.name.casefold() == file_name.casefold() and path.is_file():
                return [path]
    except OSError:
        pass
    return []


def header_names(header: list[str], column_count: int) -> list[str]:
    return [
        header[i] if i < len(header) and header[i].strip() else default_column_name(i)
        for i in range(column_count)
    ]


def load_aux(folder: Path, file_name: str) -> AuxTable | None:
    """補助 CSV を読む。見つからなければ None。

    分割されたファイルの列名が違うときは、列名を合わせてつなげ（ない列は空欄）、警告を足す。
    """
    paths = find_aux_files(folder, file_name)
    if not paths:
        return None
    columns: list[str] = []
    parts: list[tuple[str, list[str], list[list[str]]]] = []
    warnings: list[str] = []
    for path in paths:
        result = load_csv(path)
        warnings.extend(f"{path.name}: {w}" for w in result.warnings)
        if not result.rows:
            continue
        names = header_names(result.rows[0], result.column_count)
        for name in names:
            if name not in columns:
                columns.append(name)
        parts.append((path.name, names, result.rows[1:]))
    if len(parts) > 1 and any(names != parts[0][1] for _n, names, _r in parts[1:]):
        warnings.append("補助 CSV のファイルによって列名が違うため、列名を合わせてつなげました")

    rows: list[list[str]] = []
    origins: list[tuple[str, int]] = []
    for name, names, data in parts:
        positions = [columns.index(n) for n in names]
        for number, row in enumerate(data, start=1):
            merged = [""] * len(columns)
            for value, position in zip(row, positions):
                if not merged[position]:  # 同じ列名が重なったら最初の列
                    merged[position] = value
            rows.append(merged)
            origins.append((name, number))
    return AuxTable(columns, rows, origins, [p.name for p in paths], warnings)


def _sort_key_function(keys: list[str]):
    """キーの比べ方。空欄以外がすべて数値として読めれば数値の順、そうでなければ文字列の順。"""
    filled = [k for k in keys if k.strip()]
    if filled and all(to_number(k) is not None for k in filled):
        return lambda text: to_number(text)
    return lambda text: text


def merge_order(main_keys: list[str], aux_keys: list[str]) -> list[int]:
    """メインの行（0 以上）と補助の行（~j）を、キーの順に差し込んだ並びを返す。

    メインの行は並べ替えない。キーが空欄のメインの行は、差し込む位置の判断に使わない。
    キーが空欄の補助の行は末尾に置く。
    """
    key = _sort_key_function(main_keys + aux_keys)
    pending = sorted(
        (j for j in range(len(aux_keys)) if aux_keys[j].strip()), key=lambda j: key(aux_keys[j])
    )
    blank_aux = [j for j in range(len(aux_keys)) if not aux_keys[j].strip()]
    order: list[int] = []
    position = 0
    for i, main_key in enumerate(main_keys):
        if main_key.strip():
            value = key(main_key)
            while position < len(pending) and key(aux_keys[pending[position]]) < value:
                order.append(~pending[position])
                position += 1
        order.append(i)
    order.extend(~j for j in pending[position:])
    order.extend(~j for j in blank_aux)
    return order
