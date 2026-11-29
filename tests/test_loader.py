from pathlib import Path

from csv_viewer.loader import decode_bytes, detect_delimiter, discover_files, load_csv


def touch(path: Path, text: str = "a,b\n1,2\n", encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode(encoding))
    return path


def test_discover_files_numeric_order_and_ignores_others(tmp_path: Path):
    for name in ["OC_10.csv", "OC_2.csv", "OC_1.csv", "other.csv", "OC_a.csv", "OC_3.txt", "XOC_4.csv"]:
        touch(tmp_path / name)
    touch(tmp_path / "sub" / "OC_5.csv")
    (tmp_path / "OC_6.csv").mkdir()  # フォルダは対象外

    numbers = [entry.number for entry in discover_files(tmp_path)]

    assert numbers == [1, 2, 10]


def test_discover_files_zero_padding_counts_as_same_number(tmp_path: Path):
    touch(tmp_path / "OC_01.csv")
    touch(tmp_path / "OC_1.csv")
    touch(tmp_path / "oc_2.CSV")

    entries = discover_files(tmp_path)

    assert [(e.number, e.path.name) for e in entries] == [(1, "OC_1.csv"), (2, "oc_2.CSV")]


def test_discover_files_missing_folder(tmp_path: Path):
    assert discover_files(tmp_path / "nothing") == []


def test_decode_utf8_bom_sjis_and_fallback():
    assert decode_bytes("﻿名前".encode("utf-8"))[:2] == ("名前", "UTF-8 (BOM付き)")
    assert decode_bytes("名前".encode("utf-8"))[:2] == ("名前", "UTF-8")
    assert decode_bytes("名前".encode("cp932"))[:2] == ("名前", "Shift_JIS")
    text, _, warnings = decode_bytes(b"\x81\xff\xff")
    assert "�" in text and warnings


def test_detect_delimiter():
    assert detect_delimiter("a,b,c\n1,2,3\n") == ","
    assert detect_delimiter("a\tb\tc\n1\t2,5\t3\n") == "\t"
    assert detect_delimiter("a;b\n1;2\n") == ";"
    assert detect_delimiter("only\none\n") == ","


def test_load_csv_pads_ragged_rows_and_warns(tmp_path: Path):
    path = touch(tmp_path / "OC_1.csv", "a,b,c\n1,2,3\n4,5\n\n6,7,8,9\n")

    result = load_csv(path)

    assert result.column_count == 4
    assert result.rows == [
        ["a", "b", "c", ""],
        ["1", "2", "3", ""],
        ["4", "5", "", ""],
        ["6", "7", "8", "9"],
    ]
    assert len(result.warnings) == 1


def test_load_csv_quoted_newlines_and_sjis(tmp_path: Path):
    path = touch(tmp_path / "OC_1.csv", '名前,メモ\r\n山田,"1行目\r\n2行目"\r\n', "cp932")

    result = load_csv(path)

    assert result.encoding == "Shift_JIS"
    assert result.rows == [["名前", "メモ"], ["山田", "1行目\r\n2行目"]]
    assert result.warnings == []


def test_load_csv_unreadable(tmp_path: Path):
    result = load_csv(tmp_path / "OC_9.csv")
    assert result.rows == [] and result.warnings
