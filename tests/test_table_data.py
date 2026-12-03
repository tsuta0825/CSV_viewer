from csv_viewer.table_data import (
    TableData,
    changed_positions,
    compute_column_order,
    to_number,
    to_tsv,
)

RAW = [
    ["id", "name", "score"],
    ["1", "Bob", "10"],
    ["2", "alice", ""],
    ["3", "Carol", "9"],
    ["4", "dave", "1,000"],
]


def make():
    return TableData([list(r) for r in RAW], 3)


def test_first_row_is_header():
    assert make().columns == ["id", "name", "score"]
    assert make().row_count == 4


def test_blank_or_missing_header_name_gets_default():
    data = TableData([["a", " ", "c", ""], ["1", "2", "3", "4", "5"]], 5)
    assert data.columns == ["a", "列2", "c", "列4", "列5"]


def test_empty_file():
    data = TableData([], 0)
    assert data.columns == [] and data.row_count == 0


def test_to_number():
    assert to_number(" 1,234.5 ") == 1234.5
    assert to_number("-3e2") == -300
    for text in ["", "abc", "nan", "inf", "1_000", "1.2.3"]:
        assert to_number(text) is None


def test_numeric_column_detection():
    data = make()
    assert data.is_numeric(2)  # 空欄と "1,000" があっても数値の列
    assert not data.is_numeric(1)


def test_row_order_without_change_filter_is_file_order():
    assert make().row_order() == [0, 1, 2, 3]


def test_column_order_fixed_then_priority_then_rest():
    columns = ["a", "b", "c", "d", "e", "f"]
    assert compute_column_order(columns, []) == [0, 1, 2, 3, 4, 5]
    assert compute_column_order(columns, ["f", "d"]) == [0, 1, 2, 5, 3, 4]
    # 固定列・存在しない列・重複は無視する
    assert compute_column_order(columns, ["b", "zzz", "e", "e"]) == [0, 1, 2, 4, 3, 5]
    assert compute_column_order(["a", "b"], ["b"]) == [0, 1]


def test_to_tsv_quotes_special_cells():
    assert to_tsv([["a", "b"], ["c\td", 'say "hi"'], ["x\ny", ""]]) == (
        'a\tb\r\n"c\td"\t"say ""hi"""\r\n"x\ny"\t'
    )


def test_fast_change_detection_matches_same_value():
    import random

    from csv_viewer.table_data import TableData, same_value

    pool = [
        "1", "01", "1.0", "1,000", "1000", "", "  ", " 1 ", "abc", "nan", "inf", "1e3", "1_0",
        "0", "-0", ".5", "0.50", "１", "１.５", "1.5", "1e999", "+3.25", "3.25",
        "山", ",,1", ".", "-", "1.e5", "　3", "Infinity",
    ]
    for a in pool:
        for b in pool:
            data = TableData([["h"], [b], [a]], 1)
            assert (data.column_change(0)[1] == 1) == (a != b and not same_value(a, b)), (a, b)
    random.seed(1)
    numbers = ["1", "1.0", "1000", "1e3", "0", "-0", ".5", "0.50", "3.25", "1,000", ""]
    for values in (pool, numbers, numbers[:-2]):
        rows = [[random.choice(values), random.choice(pool)] for _ in range(400)]
        data = TableData([["a", "b"]] + rows, 2)
        for column in range(2):
            expected = {
                i
                for i in range(1, len(rows))
                if rows[i][column] != rows[i - 1][column]
                and not same_value(rows[i][column], rows[i - 1][column])
            }
            assert changed_positions(data.column_changes()[column]) == expected


def _expected_changes(values):
    from csv_viewer.table_data import same_value

    return {i for i in range(1, len(values)) if values[i] != values[i - 1] and not same_value(values[i], values[i - 1])}


def test_change_detection_with_few_changes_matches_same_value():
    """変化の少ない列（文字列が違う行だけを数値で確かめるやり方）でも same_value と同じ。"""
    import random

    from csv_viewer.table_data import _changed_flags, changed_positions

    random.seed(2)
    pool = ["1", "1.0", "1,000", "1000", "", " ", "abc", "01", "1e3", "-0", "0", "nan", "2", " 2 "]
    for rate in (0.0, 0.01, 0.04, 0.2):
        for extra in ([], ["１", "１.０"]):  # 全角数字があるときは 1 行ずつ比べる
            values, current = [], "1"
            for _ in range(10_000):
                if random.random() < rate:
                    current = random.choice(pool + extra)
                values.append(current)
            assert changed_positions(_changed_flags(values)) == _expected_changes(values), (rate, extra)
            assert changed_positions(_changed_flags(tuple(values))) == _expected_changes(values)


def test_precompute_changes_fills_cache_and_can_be_cancelled():
    rows = [[str(i), "d", "n", str(i // 3), "x" if i < 5 else "y"] for i in range(10)]
    data = TableData([["id", "date", "name", "a", "b"]] + rows, 5)
    seen = []
    assert data.precompute_changes(seen.append)
    assert seen == [1, 2, 3, 4, 5]
    assert set(data._changes) == {3, 4}  # 固定列は比べない
    assert changed_positions(data.column_change(3)) == {3, 6, 9}
    assert changed_positions(data.column_change(4)) == {5}

    other = TableData([["id", "date", "name", "a", "b"]] + rows, 5)
    assert not other.precompute_changes(cancelled=lambda: True)
    assert other._changes == {}


def test_numeric_detection_by_unique_values():
    rows = [["1,000", "1", "", "１２", "nan", "1_0", " 3 "], ["2.5", "x", " ", "3", "1", "2", "1e3"]]
    data = TableData([list("abcdefg")] + rows, 7)
    assert [data.is_numeric(i) for i in range(7)] == [True, False, False, True, False, False, True]
