from csv_viewer.table_data import TableData, compute_column_order, to_number, to_tsv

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
            assert (1 in data.column_change(0)) == (a != b and not same_value(a, b)), (a, b)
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
            assert data.column_changes()[column] == expected
