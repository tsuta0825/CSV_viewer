"""Rust 版が Python 版と同じ結果になるかを確かめるための、入力と正解（Python 版の結果）を書き出す。

    uv run python scripts/make_rust_fixtures.py

rust/core/tests/fixtures/*.json に書く。Rust の tests/python_compat.rs がこれを読んで比べる。
Python 版の決まりを変えたら、作り直してコミットする。
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import tempfile

from csv_viewer.loader import decode_bytes, detect_delimiter, load_csv
from csv_viewer.table_data import TableData, is_blank, same_value, to_number

OUT = Path(__file__).resolve().parent.parent / "rust" / "core" / "tests" / "fixtures"
rng = random.Random(20261204)

# 数値の判定で間違えやすい文字列
NUMBER_POOL = [
    "1", "01", "1.0", "1,000", "1000", "", "  ", " 1 ", "abc", "nan", "inf", "-inf", "Infinity", "1e3", "1E3",
    "1_0", "0", "-0", "+0", ".5", "0.50", "5.", "１", "１.５", "1.5", "1e999", "-1e999", "+3.25", "3.25", "山",
    ",,1", ".", "-", "+", "1.e5", "　3", "3　", "\t4\n", "²", "①", "٣", "१२", "1 2", "1,2,3", "e5", "1e", "1e+",
    "1e+5", "0x10", "1/2", "１２３４５", "1.2.3", "--1", "+-1", "0001", "00", "1.", "-.5", "NaN", "nan1",
    " 1 ", " 1", "1 ", "\x1c1\x1f", "1,000.5", "1,,000", ",", "12345678901234567890",
    "0.1", "0.10000000000000001", "3.141592653589793238", "1e-400", "4.9e-324", "٫5", "1٬000",
]


def number_cases():
    values = list(NUMBER_POOL)
    alphabet = "0123456789,.-+eE _ａ１０　 x"
    for _ in range(3000):
        values.append("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 7))))
    values = list(dict.fromkeys(values))
    numbers = []
    for v in values:
        n = to_number(v)
        numbers.append({"text": v, "number": None if n is None else repr(n), "blank": is_blank(v)})
    pairs = []
    for _ in range(20000):
        a, b = rng.choice(values), rng.choice(values)
        pairs.append([a, b, same_value(a, b)])
    for a in NUMBER_POOL:
        for b in NUMBER_POOL:
            pairs.append([a, b, same_value(a, b)])
    return {"numbers": numbers, "pairs": pairs}


def csv_cases():
    """区切り文字・引用符・改行・空白・日本語を混ぜた、わざと崩れた CSV。"""
    pieces = ["a", "b", "1", ",", ",", "\t", ";", '"', '"', '""', "\n", "\r\n", "\r", " ", "名", "　", "x y"]
    cases = []
    for _ in range(3000):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 40)))
        cases.append(text)
    # 規則正しい CSV も（区切り文字の判定）
    for delimiter in [",", "\t", ";"]:
        for _ in range(200):
            cols = rng.randint(1, 6)
            lines = []
            for _ in range(rng.randint(1, 8)):
                cells = [rng.choice(["1", "abc", "a,b", "x;y", "p\tq", '"q"', "", " "]) for _ in range(cols)]
                if rng.random() < 0.2:
                    cells = cells[: rng.randint(0, cols)]
                lines.append(delimiter.join(cells))
            cases.append(rng.choice(["\n", "\r\n"]).join(lines) + rng.choice(["", "\n"]))
    result = []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "OC_1.csv"
        for text in cases:
            path.write_bytes(text.encode("utf-8"))
            loaded = load_csv(path)  # 実際の読み込みと同じ流れ（列数をそろえ、列名を作る）
            data = TableData(loaded.rows, loaded.column_count)
            result.append({
                "text": text,
                "delimiter": loaded.delimiter,
                "columns": data.columns,
                "rows": data.rows,
                "warnings": loaded.warnings,
            })
    # 区切り文字の判定: 64K 文字を超える長い文字列（先頭だけを見る）
    long = "a;b\n" * 20000 + "x,y,z\n" * 10
    result.append({"text": long, "delimiter": detect_delimiter(long), "columns": None, "rows": None, "warnings": None})
    return result


def decode_cases():
    """文字コードの判定（Shift_JIS・壊れたバイト列）。"""
    samples = [
        "名前,メモ\r\n".encode("cp932"),
        "①②ⅠⅡ㈱～－".encode("cp932"),
        "髙﨑".encode("cp932"),
        "﻿名前".encode("utf-8"),
        "名前".encode("utf-16"),
        "abc".encode("utf-16-le"),
        b"\x81\xff\xff",
        b"\x80\xa0\xfd\xfe\xff",
        b"\x82",
        b"\xef\xbb\xbf\xff",
    ]
    for _ in range(300):
        samples.append(bytes(rng.randint(0x20, 0xFF) for _ in range(rng.randint(1, 12))))
    out = []
    for data in samples:
        text, label, warnings = decode_bytes(data)
        out.append({"bytes": data.hex(), "text": text, "label": label, "warned": bool(warnings)})
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in [("numbers", number_cases()), ("csv", csv_cases()), ("decode", decode_cases())]:
        path = OUT / f"{name}.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=None), encoding="utf-8")
        print(path.name, path.stat().st_size)


if __name__ == "__main__":
    main()
