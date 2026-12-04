"""Python 版の画面の速さを測る。Rust 版の --bench-ops（rust/app/ui/benchOps.ts）と同じ操作を順に行う。

    uv run python scripts/bench_gui.py <フォルダ> --settings <設定ファイル>

操作ごとに、画面を描き終わるまで（processEvents と grab）の秒数を 1 行の JSON で出す。
最初の表を描き終えたら {"name": "first", "epoch": ...}（1970 年からのミリ秒）を出すので、
起動を命じた時刻と比べれば「起動から最初の表まで」が分かる。最後に {"name": "done"} を出して待つ
（その間にメモリを測り、測る側が終わらせる）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from csv_viewer.main_window import MainWindow  # noqa: E402
from csv_viewer.settings import AppSettings  # noqa: E402


def emit(record: dict) -> None:
    print(json.dumps(record, ensure_ascii=False), flush=True)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder")
    parser.add_argument("--settings", required=True)
    args = parser.parse_args()

    app = QApplication(sys.argv)
    win = MainWindow(AppSettings(Path(args.settings)))
    win.max_cached_cells = 10**12  # Rust 版と同じく、メモリの上限で断らない
    win.show()
    win.open_folder(Path(args.folder).resolve())
    app.processEvents()
    win.grab()
    emit({"name": "first", "epoch": time.time() * 1000})

    def step(name: str, action) -> None:
        start = time.perf_counter()
        action()
        app.processEvents()
        win.grab()  # 描き終わるまで
        seconds = time.perf_counter() - start
        model = win.table.model()
        shape = [model.rowCount(), model.columnCount()] if model is not None else None
        emit({"name": name, "seconds": [seconds], "shape": shape})

    def tab(number: str):
        index = next(i for i, s in enumerate(win.states) if str(s.entry.number) == number)
        return lambda: win.tab_bar.setCurrentIndex(index)

    def filter_text(text: str):
        # 入力したのと同じく、文字を変えてから（待たずに）絞り込む
        return lambda: (win.filter_edit.setText(text), win._flush_filter())

    def tabs_in_order() -> None:
        for i in range(min(30, len(win.states))):
            win.tab_bar.setCurrentIndex(i)
            app.processEvents()
            win.grab()

    def combine() -> None:
        win.set_combined(True)
        win.wait_for_combine()

    step("OC_100 のタブへ", tab("100"))
    step("変化した行だけ オン", lambda: win.set_change_filter(True))
    step("変化した行だけ オフ", lambda: win.set_change_filter(False))
    step("変化したセルを強調 オン", lambda: win.set_change_highlight(True))
    step("変化したセルを強調 オフ", lambda: win.set_change_highlight(False))
    step("列名フィルタ「1」", filter_text("1"))
    step("列名フィルタを消す", filter_text(""))
    step("補助 CSV を差し込む オン", lambda: win.set_aux_insert(True))
    step("補助 CSV を差し込む オフ", lambda: win.set_aux_insert(False))
    step("OC_8 のタブへ", tab("8"))
    step("タブを 30 個順に", tabs_in_order)
    step("全部つなげて表示", combine)
    step("変化した行だけ オン（つなげた表）", lambda: win.set_change_filter(True))
    step("変化した行だけ オフ（つなげた表）", lambda: win.set_change_filter(False))
    emit({"name": "done"})
    app.exec()


if __name__ == "__main__":
    main()
