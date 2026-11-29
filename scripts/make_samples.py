"""動作確認用のサンプル CSV を samples/ に作る。

    uv run python scripts/make_samples.py [--cols 800] [--rows 200] [--big-rows 10000]

- OC_1〜OC_100（OC_7 と OC_50 は欠番）。列数は --cols（既定 800）
  先頭 12 列は ID・日付・顧客名…、残りは「売上_001」「在庫_002」のような列
- OC_2 は Shift_JIS、OC_3 はタブ区切り、OC_4 は列数が崩れた行あり、OC_5 は BOM 付き UTF-8
- OC_6 は一部の列名が違う（列セットの「ない列は無視」の確認用）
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
BASE_HEADER = ["ID", "日付", "顧客名", "都市", "商品", "数量", "単価", "金額", "担当", "ステータス", "メモ", "備考"]
CITIES = ["東京", "大阪", "名古屋", "札幌", "福岡", "Sendai", "Kobe"]
PRODUCTS = ["りんご", "みかん", "Banana", "Grape", "メロン", "キウイ"]
NAMES = ["山田", "佐藤", "鈴木", "Tanaka", "Smith", "高橋", "伊藤"]
STATUS = ["完了", "保留", "キャンセル", "処理中"]

# 追加の列の種類: (列名の頭, 値の作り方)
EXTRA_KINDS = [
    ("売上", lambda r: f"{r.randint(0, 5_000_000):,}"),
    ("原価", lambda r: str(r.randint(0, 3_000_000))),
    ("利益率", lambda r: f"{r.uniform(-20, 60):.1f}"),
    ("在庫", lambda r: str(r.randint(0, 999))),
    ("評価", lambda r: str(r.randint(1, 5))),
    ("更新日", lambda r: f"2026-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}"),
    ("区分", lambda r: r.choice(["A", "B", "C", "特", "一般", "VIP"])),
    ("コード", lambda r: f"X{r.randint(0, 99999):05d}"),
    ("フラグ", lambda r: r.choice(["", "", "", "1"])),
    ("地域", lambda r: r.choice(CITIES)),
    ("コメント", lambda r: r.choice(["", "", "", "確認済み", "要フォロー", "折り返し連絡, 済"])),
]


def make_header(column_count: int) -> list[str]:
    header = BASE_HEADER[:column_count]
    for i in range(column_count - len(header)):
        prefix, _ = EXTRA_KINDS[i % len(EXTRA_KINDS)]
        header.append(f"{prefix}_{i + 1:03d}")
    return header


def make_rows(count: int, column_count: int, seed: int) -> list[list[str]]:
    rng = random.Random(seed)
    extra_makers = [EXTRA_KINDS[i % len(EXTRA_KINDS)][1] for i in range(column_count - len(BASE_HEADER))]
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

    header = make_header(args.cols)
    for n in range(1, 101):
        if n in (7, 50):
            continue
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
            rows[0] = [name.replace("売上", "旧売上") for name in rows[0]]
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
