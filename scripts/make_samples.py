"""動作確認用のサンプル CSV を samples/ に作る。

    uv run python scripts/make_samples.py [--cols 800] [--rows 200] [--big-rows 10000]

- OC_1〜OC_100（OC_7 と OC_50 は欠番）。列数は --cols（既定 800）
  列名は実際のファイルと同じく英数字。先頭 12 列は id・date・customer…、
  残りは「sales_001」「stock_004」のような列
- 列の日本語名を書いた C のソース OutputWrapper.c（Shift_JIS）も置く。
  設定 → 設定… → 日本語名 でこのファイルを選んで「C ファイルから取得」すると、見出しが 2 段になる
- OC_2 は Shift_JIS、OC_3 はタブ区切り、OC_4 は列数が崩れた行あり、OC_5 は BOM 付き UTF-8
- OC_6 は一部の列名が違う（sales → old_sales。列セットの「ない列は無視」の確認用）
- OC_8 はログのような形（変化フィルタの確認用）。行ごとに値を引き継ぎ、ときどきだけ変える。
  stock_* の列は毎行変わる（「変化フィルタの設定…」の自動検出で候補に出る）
- 補助 CSV の差し込みの確認用に event_1.csv・event_2.csv（OC_8 の時刻に合わせたイベント）。
  設定の「補助 CSV」タブで、ファイル名 event_#.csv、メインのキー列 date、補助のキー列 date にする
- OC_100 は行の多いファイル（--big-rows）
- 対象外のファイル（other.csv、OC_x.csv、sub/OC_101.csv）も置く
"""

from __future__ import annotations

import argparse
import csv
import random
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "samples"
# (列名, 日本語名)
BASE_COLUMNS = [
    ("id", "ID"),
    ("date", "日付"),
    ("customer", "顧客名"),
    ("city", "都市"),
    ("product", "商品"),
    ("qty", "数量"),
    ("unit_price", "単価"),
    ("amount", "金額"),
    ("staff", "担当"),
    ("status", "ステータス"),
    ("memo", "メモ"),
    ("note", "備考"),
]
BASE_HEADER = [name for name, _ in BASE_COLUMNS]
CITIES = ["東京", "大阪", "名古屋", "札幌", "福岡", "Sendai", "Kobe"]
PRODUCTS = ["りんご", "みかん", "Banana", "Grape", "メロン", "キウイ"]
NAMES = ["山田", "佐藤", "鈴木", "Tanaka", "Smith", "高橋", "伊藤"]
STATUS = ["完了", "保留", "キャンセル", "処理中"]

# 追加の列の種類: (列名の頭, 日本語名の頭, 値の作り方)
EXTRA_KINDS = [
    ("sales", "売上", lambda r: f"{r.randint(0, 5_000_000):,}"),
    ("cost", "原価", lambda r: str(r.randint(0, 3_000_000))),
    ("margin", "利益率", lambda r: f"{r.uniform(-20, 60):.1f}"),
    ("stock", "在庫", lambda r: str(r.randint(0, 999))),
    ("rating", "評価", lambda r: str(r.randint(1, 5))),
    ("updated", "更新日", lambda r: f"2026-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}"),
    ("class", "区分", lambda r: r.choice(["A", "B", "C", "特", "一般", "VIP"])),
    ("code", "コード", lambda r: f"X{r.randint(0, 99999):05d}"),
    ("flag", "フラグ", lambda r: r.choice(["", "", "", "1"])),
    ("region", "地域", lambda r: r.choice(CITIES)),
    ("comment", "コメント", lambda r: r.choice(["", "", "", "確認済み", "要フォロー", "折り返し連絡, 済"])),
]


def make_columns(column_count: int) -> list[tuple[str, str]]:
    """(列名, 日本語名) の一覧。"""
    columns = BASE_COLUMNS[:column_count]
    for i in range(column_count - len(columns)):
        prefix, japanese, _ = EXTRA_KINDS[i % len(EXTRA_KINDS)]
        columns.append((f"{prefix}_{i + 1:03d}", f"{japanese}_{i + 1:03d}"))
    return columns


def write_c_source(path: Path, columns: list[tuple[str, str]]) -> None:
    """実際のソースと同じ形の配列。8 番目が列名、9 番目が日本語名。一部は日本語名なし。"""
    lines = [
        "/* 列の日本語名（csv_viewer のサンプル） */",
        "#include \"value_info.h\"",
        "",
        "ValueInfo OutputWrapper[] = {",
    ]
    for i, (name, japanese) in enumerate(columns):
        if i % 50 == 49:
            continue  # 日本語名がない列（見出しの上段が空欄になる）
        lines.append(
            f"    {{VAL_{i:04d}, TYPE_STR, 0, {i}, NULL, 0, FLAG_NONE, \"{name}\", \"{japanese}\", 0}},"
        )
    lines.append("};")
    path.write_text("\r\n".join(lines) + "\r\n", encoding="cp932")


def make_rows(count: int, column_count: int, seed: int) -> list[list[str]]:
    rng = random.Random(seed)
    extra_makers = [EXTRA_KINDS[i % len(EXTRA_KINDS)][2] for i in range(column_count - len(BASE_HEADER))]
    rows = []
    for i in range(1, count + 1):
        quantity = rng.randint(1, 50)
        price = rng.choice([120, 250, 980, 1500, 3200])
        memo = rng.choice(["", "", "急ぎ", "要確認, 再送", '「特急」"VIP"', "長いメモ " * rng.randint(1, 12)])
        row = [
            str(i),
            f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
            rng.choice(NAMES) + f"{rng.randint(1, 999):03d}",
            rng.choice(CITIES),
            rng.choice(PRODUCTS),
            str(quantity),
            str(price),
            "" if rng.random() < 0.05 else f"{quantity * price:,}",
            rng.choice(NAMES),
            rng.choice(STATUS),
            memo,
            "" if rng.random() < 0.7 else "備考あり",
        ][:column_count]
        row.extend(make(rng) for make in extra_makers)
        rows.append(row)
    return rows


def make_log_rows(count: int, column_count: int, seed: int) -> list[list[str]]:
    """前の行の値を引き継ぎ、セルごとにまれに変える。stock_* の列と固定列は毎行変わる。"""
    rng = random.Random(seed)
    header = [name for name, _ in make_columns(column_count)]
    first = make_rows(1, column_count, seed)[0]
    rows = []
    previous = first
    for i in range(1, count + 1):
        row = list(previous)
        row[0] = str(i)
        if column_count > 1:
            row[1] = log_time(i)
        for c in range(3, column_count):
            if header[c].startswith("stock_"):
                row[c] = str(i)
            elif rng.random() < 0.0005:
                row[c] = make_rows(1, column_count, rng.randint(0, 10**6))[0][c]
        rows.append(row)
        previous = row
    return rows


def log_time(i: int) -> str:
    return f"2026-12-01 09:{i // 60 % 60:02d}:{i % 60:02d}"


def make_event_rows(count: int, seed: int) -> list[list[str]]:
    """OC_8 の時刻の間に入るイベント（補助 CSV の確認用）。"""
    rng = random.Random(seed)
    events = ["警報 温度高", "警報解除", "操作 モード切替", "操作 速度変更", "通信エラー", "再起動"]
    rows = []
    for second in sorted(rng.sample(range(1, count), 30)):
        rows.append([log_time(second), rng.choice(events), str(rng.randint(1, 3)), rng.choice(NAMES)])
    return rows


def write(path: Path, rows: list[list[str]], delimiter: str = ",", encoding: str = "utf-8") -> None:
    with path.open("w", encoding=encoding, newline="") as f:
        csv.writer(f, delimiter=delimiter, lineterminator="\r\n").writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cols", type=int, default=800, help="列数（既定 800）")
    parser.add_argument("--rows", type=int, default=200, help="通常のファイルの行数（既定 200）")
    parser.add_argument("--big-rows", type=int, default=10_000, help="OC_100 の行数（既定 10000）")
    args = parser.parse_args()

    if ROOT.exists():
        shutil.rmtree(ROOT)
    (ROOT / "sub").mkdir(parents=True)

    columns = make_columns(args.cols)
    header = [name for name, _ in columns]
    write_c_source(ROOT / "OutputWrapper.c", columns)
    for n in range(1, 101):
        if n in (7, 50):
            continue
        if n == 8:
            rows = [list(header)] + make_log_rows(1200, args.cols, seed=n)
            events = make_event_rows(1200, seed=n)
            event_header = ["date", "event", "level", "operator"]
            write(ROOT / "event_1.csv", [event_header] + events[:15])
            write(ROOT / "event_2.csv", [event_header] + events[15:])
        else:
            rows = [list(header)] + make_rows(args.big_rows if n == 100 else args.rows, args.cols, seed=n)
        path = ROOT / f"OC_{n}.csv"
        if n == 2:
            write(path, rows, encoding="cp932")
        elif n == 3:
            write(path, rows, delimiter="\t")
        elif n == 4:
            rows[5] = rows[5][:4]
            rows[9] = rows[9] + ["余分な列"]
            write(path, rows)
        elif n == 5:
            write(path, rows, encoding="utf-8-sig")
        elif n == 6:
            rows[0] = [name.replace("sales", "old_sales") for name in rows[0]]
            write(path, rows)
        else:
            write(path, rows)

    write(ROOT / "other.csv", [["対象外"]])
    write(ROOT / "OC_x.csv", [["対象外"]])
    write(ROOT / "sub" / "OC_101.csv", [["対象外"]])

    total = sum(p.stat().st_size for p in ROOT.glob("OC_*.csv"))
    big = (ROOT / "OC_100.csv").stat().st_size
    print(f"作成しました: {ROOT}（{args.cols} 列、合計 {total / 1e6:.0f}MB、OC_100.csv {big / 1e6:.0f}MB）")


if __name__ == "__main__":
    main()
