"""Python 版の中身（画面なし）の速さを測る。Rust 版の rust/core/examples/bench_core.rs と同じ手順。

    uv run python scripts/bench_core.py [フォルダ] [--repeat 3]

1 件ごとに {"name": ..., "seconds": [...]} を 1 行の JSON で出す（Rust 版と同じ名前・同じ順）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from csv_viewer.coloring import ColorRule, Condition, evaluate_rules  # noqa: E402
from csv_viewer.combined import load_and_combine  # noqa: E402
from csv_viewer.loader import discover_files, load_csv  # noqa: E402
from csv_viewer.table_data import TableData  # noqa: E402

RULES = [
    ColorRule("キャンセル", "#ffd54f", [Condition("status", "equals", "キャンセル")]),
    ColorRule("多い", "#8e2430", [Condition("qty", "ge", "40")]),
]


def measure(name: str, repeat: int, prepare, run) -> None:
    """prepare() で毎回まっさらな材料を作り、run(材料) の時間だけを測る。"""
    seconds = []
    for _ in range(repeat):
        material = prepare()
        start = time.perf_counter()
        run(material)
        seconds.append(time.perf_counter() - start)
    print(json.dumps({"name": name, "seconds": seconds}, ensure_ascii=False), flush=True)


def table(path: Path) -> TableData:
    result = load_csv(path)
    return TableData(result.rows, result.column_count)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", nargs="?", default="samples")
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    folder = Path(args.folder)
    repeat = args.repeat
    big, middle, small = folder / "OC_100.csv", folder / "OC_8.csv", folder / "OC_1.csv"

    for path in (big, middle, small):
        measure(f"読み込み {path.name}", repeat, lambda: None, lambda _, p=path: table(p))

    def changed(t: TableData) -> None:
        t.row_order(t.compared_columns([]))

    def highlight(t: TableData) -> None:
        t.column_changes()

    def numeric(t: TableData) -> None:
        for c in range(t.column_count):
            t.is_numeric(c)

    measure("変化した行だけ OC_100.csv", repeat, lambda: table(big), changed)
    measure("変化したセルの印 OC_100.csv", repeat, lambda: table(big), highlight)
    measure("数値の列か OC_100.csv（全列）", repeat, lambda: table(big), numeric)
    measure("色のルール OC_100.csv", repeat, lambda: table(big), lambda t: evaluate_rules(t, RULES))

    entries = discover_files(folder)
    measure(
        f"全部つなげる（{len(entries)} ファイルを読んで）",
        repeat,
        lambda: [(e, None) for e in entries],
        lambda items: load_and_combine(items),
    )
    combined = load_and_combine([(e, None) for e in entries]).data
    measure("変化した行だけ（つなげた表）", repeat, lambda: TableData([combined.columns] + combined.rows, combined.column_count), changed)
    measure("色のルール（つなげた表）", 1 if repeat > 1 else repeat, lambda: combined, lambda t: evaluate_rules(t, RULES))


if __name__ == "__main__":
    main()
