import pytest

from csv_viewer.column_names import (
    ColumnNames,
    CSourceSpec,
    diff_counts,
    load_c_source,
    load_names_csv,
    names_from_csv,
    names_from_json,
    names_to_json,
    parse_c_source,
    save_names_csv,
)

SOURCE = r"""
#include "value.h"
#define FLAG(x) ((x) | 0x10)

/* ほかの配列は無視する */
OtherInfo OutputWrapper2[] = { {1, 2, 3, 4, 5, 6, 7, "dummy", "ダミー"} };

static const ValueInfo OutputWrapper[MAX_VALUE] = {
    {AAA, BBB, CCC, DDD, EEE, FFF, GGG, "price", "価格", 0},
    // コメントの中の { や , は無視する
    {AAA, FLAG(1), {1, 2}, "x,y", 'c', FFF, GGG, "qty", "数量", NULL},   /* 入れ子とカンマ */
    {AAA, BBB, CCC, DDD, EEE, FFF, GGG, NAME_MACRO, "マクロは読み飛ばす"},
    {AAA, BBB, CCC, DDD, EEE, FFF, GGG, "memo", "メモ \"備考\""},
    {AAA, BBB, CCC},
    {AAA, BBB, CCC, DDD, EEE, FFF, GGG, "price", "重複は最初を使う"},
};
"""


def test_parse_c_source_reads_8th_and_9th_fields():
    assert parse_c_source(SOURCE) == [
        ("price", "価格"),
        ("qty", "数量"),
        ("memo", 'メモ "備考"'),
        ("price", "重複は最初を使う"),
    ]


def test_parse_c_source_with_other_spec():
    spec = CSourceSpec("OtherInfo", "OutputWrapper2", 8, 9)
    assert parse_c_source(SOURCE, spec) == [("dummy", "ダミー")]


@pytest.mark.parametrize(
    "spec, message",
    [
        (CSourceSpec(array_name="Missing"), "見つかりません"),
        (CSourceSpec(column_field=1, japanese_field=2), "文字列になっている要素がありません"),
        (CSourceSpec(column_field=0), "1 以上"),
    ],
)
def test_parse_c_source_errors(spec, message):
    with pytest.raises(ValueError, match=message):
        parse_c_source(SOURCE, spec)


def test_load_c_source_shift_jis(tmp_path):
    path = tmp_path / "wrapper.c"
    path.write_bytes(SOURCE.encode("cp932"))
    assert load_c_source(path)[0] == ("price", "価格")
    with pytest.raises(ValueError, match="開けません"):
        load_c_source(tmp_path / "none.c")


def test_lookup_exact_then_case_insensitive_and_first_wins():
    names = ColumnNames([("Price", "価格"), ("price", "小文字"), ("Price", "重複")])
    assert names.lookup("Price") == "価格"
    assert names.lookup("price") == "小文字"
    assert names.lookup("PRICE") == "価格"  # 大文字小文字を区別しない一致は最初のもの
    assert names.lookup("none") == ""
    assert not ColumnNames()


def test_json_and_csv_round_trip(tmp_path):
    entries = [("price", "価格"), ("a,b", 'カンマ"と引用符')]
    assert names_from_json(names_to_json(entries)) == entries
    assert names_from_json("broken") == []

    path = tmp_path / "names.csv"
    save_names_csv(path, entries)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")  # Excel 用の BOM
    assert load_names_csv(path) == entries

    assert names_from_csv("price,価格\nqty\n,空\n") == [("price", "価格"), ("qty", "")]
    with pytest.raises(ValueError):
        names_from_csv("列名,日本語名\n")


def test_diff_counts():
    old = [("a", "あ"), ("b", "い"), ("c", "う")]
    new = [("a", "あ"), ("b", "変"), ("d", "え")]
    assert diff_counts(old, new) == (1, 1, 1)
