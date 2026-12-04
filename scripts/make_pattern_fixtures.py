"""Rust 版の試験パターン取り込みを Python 版と比べるための xlsm と、Python 版の結果（JSON）を作る。

使い方: uv run python scripts/make_pattern_fixtures.py rust/core/tests/fixtures/patterns
"""

import datetime as dt
import json
import sys
from pathlib import Path

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from csv_viewer.pattern_import import (  # noqa: E402
    PatternError,
    PatternSettings,
    SpecialColumn,
    load_pattern,
    parse_cell,
)

SPECIAL = (
    SpecialColumn("mode", (("ON", "#ff0000"), ("OFF", "#888888"))),
    SpecialColumn("judge", (("NG", "#0000ff"), ("1", "#00ff00"))),
    SpecialColumn("when", (("12:00:00", "#123123"), ("2026-12-01 09:00:00", "#456456"))),
    SpecialColumn("none", (("x", "#000000"),)),
)


def make_pattern(path, sheet_title="試験", time_cell="B12", column_cell="D8"):
    book = Workbook()
    book.active.title = "表紙"
    sheet = book.create_sheet(sheet_title, 0) if sheet_title else book.active
    (t_row, t_col), (n_row, n_col) = parse_cell(time_cell), parse_cell(column_cell)
    times = [dt.time(9, 1, 20), 0.5, "9:01:22", dt.datetime(2026, 12, 1, 23, 59, 59), "メモ"]
    for i, value in enumerate(times):
        sheet.cell(t_row + i, t_col, value)
    for i, name in enumerate(["speed", "mode", "unused", 12.0]):
        sheet.cell(n_row, n_col + i, name)
    sheet.cell(n_row, n_col + 5, "空欄の後ろは読まない")
    sheet.cell(t_row, n_col, 100)
    sheet.cell(t_row + 2, n_col + 1, "ON")
    sheet.cell(t_row + 3, n_col + 3, 0)
    sheet.cell(t_row + 6, t_col, dt.time(10, 0, 0))
    book.save(path)


def make_special(path):
    book = Workbook()
    sheet = book.active
    for i, second in enumerate(range(20, 24)):
        sheet.cell(12 + i, 2, dt.time(9, 1, second))
    for i, name in enumerate(["speed", "mode", "judge"]):
        sheet.cell(8, 4 + i, name)
    sheet["D12"] = 1
    sheet["E12"] = "ON"
    sheet["F12"] = "NG"
    sheet["E13"] = " OFF "
    sheet["E14"] = "???"
    sheet["F14"] = 1.0
    book.save(path)


def make_edge(path):
    """いろいろな型のセル。"""
    book = Workbook()
    sheet = book.active
    times = [
        dt.time(9, 1, 20, 500_000),  # ちょうど半分の秒（偶数への丸め）
        dt.time(9, 1, 21, 500_000),
        dt.timedelta(days=1, hours=2, minutes=3, seconds=4),  # [h]:mm:ss
        dt.datetime(2026, 12, 1, 23, 59, 59, 999_600),  # 日をまたぐ丸め
        1,
        True,
        "x 9:1",
        "08:30 と 09:00",
        "０９:１５:３０",
        -0.25,
        dt.datetime(1900, 1, 15, 6, 0, 0),
        "9:01:22",  # 同じ時刻が 2 回
        "9:01:22",
    ]
    for i, value in enumerate(times):
        sheet.cell(12 + i, 2, value)
    names = ["speed", 1.5, True, 3, dt.time(1, 2, 3), "mode", "judge", "when", "speed"]
    for i, name in enumerate(names):
        sheet.cell(8, 4 + i, name)
    cells = {
        (12, 4): 1e20,
        (13, 4): 0.1,
        (14, 5): -2.5,
        (15, 6): False,
        (16, 7): 7,
        (17, 8): dt.time(4, 5, 6),
        (12, 9): "ON",
        (13, 9): " 1.0 ",
        (14, 10): 1.0,
        (15, 10): "NG",
        (12, 11): dt.time(12, 0, 0),
        (13, 11): dt.datetime(2026, 12, 1, 9, 0, 0),
        (14, 11): dt.timedelta(hours=30),
        (15, 11): dt.datetime(2026, 12, 1, 9, 0, 0, 250_000),
        (18, 12): "後ろの speed",
        (19, 4): "",
        (20, 4): "   ",
        (23, 9): "OFF",
        (24, 9): "ON",
    }
    for (row, column), value in cells.items():
        sheet.cell(row, column, value)
    book.save(path)


def run(path, settings):
    try:
        pattern = load_pattern(path, settings)
    except PatternError as error:
        return {"error": str(error)}
    return {
        "columns": pattern.columns,
        "times": pattern.times,
        "warnings": pattern.warnings,
        "values": {name: [[t, k] for t, k in found.items()] for name, found in pattern.values.items()},
        "time_colors": [[t, c] for t, c in pattern.time_colors(settings).items()],
        "summary": pattern.special_summary(settings),
    }


def settings_json(s: PatternSettings):
    return {
        "sheet": s.sheet,
        "time_cell": s.time_cell,
        "column_cell": s.column_cell,
        "color": s.color,
        "special": [{"column": x.column, "colors": [list(c) for c in x.colors]} for x in s.special],
    }


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    make_pattern(out / "basic.xlsm")
    make_pattern(out / "moved.xlsm", sheet_title="", time_cell="C5", column_cell="E2")
    make_special(out / "special.xlsm")
    make_edge(out / "edge.xlsm")
    (out / "broken.xlsm").write_bytes(b"not a zip")
    cases = [
        ("basic.xlsm", PatternSettings()),
        ("basic.xlsm", PatternSettings(sheet="なし")),
        ("basic.xlsm", PatternSettings(time_cell="12B")),
        ("moved.xlsm", PatternSettings(sheet="表紙", time_cell="C5", column_cell="E2")),
        ("moved.xlsm", PatternSettings(sheet="表紙")),
        ("moved.xlsm", PatternSettings(sheet="表紙", time_cell="Z5", column_cell="E2")),
        ("special.xlsm", PatternSettings(color="#cccccc", special=SPECIAL)),
        ("edge.xlsm", PatternSettings(special=SPECIAL)),
        ("edge.xlsm", PatternSettings()),
        ("broken.xlsm", PatternSettings()),
        ("basic.xlsx", PatternSettings()),
    ]
    expected = [
        {"file": name, "settings": settings_json(settings), "result": run(out / name, settings)}
        for name, settings in cases
    ]
    (out / "expected.json").write_text(json.dumps(expected, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(expected), "cases")


if __name__ == "__main__":
    main()
