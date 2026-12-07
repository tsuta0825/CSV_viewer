# /// script
# requires-python = ">=3.12"
# dependencies = ["openpyxl>=3.1.5"]
# ///
"""動作確認用のサンプル CSV を samples/ に作る。

    uv run scripts/make_samples.py [--cols 800] [--rows 200] [--big-rows 10000]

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
- 試験パターン取り込みの確認用に 試験パターン.xlsm（OC_8 の時刻と列名に合わせた試験パターン）。
  シート「試験パターン」の B12 から下に時刻、D8 から右に列名、交わるところに値。
  値のない列（memo）、CSV にない列（test_only）、CSV にない時刻（2 個）、時刻として読めないセル（1 個）も入れてある。
  補助 CSV のメインのキー列を date にしてあるか、設定の「試験パターン」タブで時刻の列を date にしてから取り込む
  （OC_8 で「時刻 19 / 21 個が当てはまる」になる）
- OC_100 は行の多いファイル（--big-rows）
- 対象外のファイル（other.csv、OC_x.csv、sub/OC_101.csv）も置く
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import random
import shutil
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.xml.constants import XLSM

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


class MacroBook(Workbook):
    """xlsm として保存するブック（マクロは入れない）。

    openpyxl はマクロのないブックを xlsx の形で書くので、そのままだと Excel が
    「拡張子とファイルの形式が一致しない」と言う。中身の種類だけ xlsm にする。
    """

    @property
    def mime_type(self):
        return XLSM


def write_test_pattern(path: Path, header: list[str]) -> None:
    """OC_8（2026-12-01 09:00:01 から 1 秒ごと、09:20:00 まで）に合わせた試験パターン。"""
    book = MacroBook()
    sheet = book.active
    sheet.title = "試験パターン"
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DDEBF7")
    sheet["B2"] = "試験パターン（サンプル）"
    sheet["B2"].font = Font(bold=True, size=14)
    sheet["B4"] = "対象: OC_8.csv の date 列（時・分・秒で比べる）"
    sheet["B5"] = "B12 から下に時刻、D8 から右に列名。値が 1 つ以上ある列だけ取り込まれる。"

    wanted = ["qty", "unit_price", "status", "flag_009", "region_010", "sales_012", "rating_016"]
    names = [name for name in wanted if name in header]
    names.insert(3, "memo")  # 値を書かない列（取り込まれない）
    names.append("test_only")  # CSV にない列（優先列にはなるが、表には出ない）
    sheet["C8"] = "列名 →"
    for i, name in enumerate(names):
        cell = sheet.cell(8, 4 + i, name)
        cell.font = bold
        cell.fill = head_fill
        sheet.column_dimensions[cell.column_letter].width = 12
    sheet["B11"] = "時刻"
    sheet["C11"] = "手順"
    for cell in (sheet["B11"], sheet["C11"]):
        cell.font = bold
        cell.fill = head_fill
    sheet.column_dimensions["B"].width = 12
    sheet.column_dimensions["C"].width = 18

    rng = random.Random(8)
    steps = [
        dt.time(9, 0, 5), dt.time(9, 0, 30), dt.time(9, 1, 0), dt.time(9, 1, 45), dt.time(9, 2, 30),
        dt.time(9, 3, 0), dt.time(9, 4, 10), dt.time(9, 5, 0), "9:06:00",  # 文字で書いた時刻
        dt.time(9, 7, 30), "確認",  # 時刻として読めない（飛ばして知らせる）
        dt.time(9, 8, 0), dt.time(9, 9, 15), dt.time(9, 10, 0), dt.time(9, 11, 40), dt.time(9, 12, 0),
        dt.time(9, 13, 30), dt.time(9, 15, 0), dt.time(9, 17, 20), dt.time(9, 20, 0),
        dt.time(8, 59, 0), dt.time(9, 30, 0),  # CSV にない時刻
    ]
    values = {
        "qty": lambda: rng.randint(1, 30),
        "unit_price": lambda: rng.choice([120, 980, 1500]),
        "status": lambda: rng.choice(["保留", "完了", "出荷済"]),
        "flag_009": lambda: rng.randint(0, 1),
        "region_010": lambda: rng.choice(["東京", "大阪", "名古屋"]),
        "sales_012": lambda: rng.randint(1000, 99999),
        "rating_016": lambda: rng.randint(1, 5),
        "test_only": lambda: "ON",
    }
    for i, step in enumerate(steps):
        row = 12 + i
        cell = sheet.cell(row, 2, step)
        if isinstance(step, dt.time):
            cell.number_format = "h:mm:ss"
        sheet.cell(row, 3, f"手順 {i + 1}")
        for j, name in enumerate(names):
            make = values.get(name)
            if make is not None and rng.random() < 0.35:
                sheet.cell(row, 4 + j, make())

    notes = book.create_sheet("メモ")
    notes["A1"] = "取り込むのはいちばん左のシート（設定の「試験パターン」タブでシート名を変えられる）。"
    book.save(path)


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

    write_test_pattern(ROOT / "試験パターン.xlsm", header)
    write(ROOT / "other.csv", [["対象外"]])
    write(ROOT / "OC_x.csv", [["対象外"]])
    write(ROOT / "sub" / "OC_101.csv", [["対象外"]])

    total = sum(p.stat().st_size for p in ROOT.glob("OC_*.csv"))
    big = (ROOT / "OC_100.csv").stat().st_size
    print(f"作成しました: {ROOT}（{args.cols} 列、合計 {total / 1e6:.0f}MB、OC_100.csv {big / 1e6:.0f}MB）")


if __name__ == "__main__":
    main()
