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


def test_numeric_sort_puts_blank_last_both_ways():
    data = make()
    assert data.is_numeric(2)
    assert data.sorted_order(2, False) == [2, 0, 3, 1]  # 9, 10, 1000, 空欄
    assert data.sorted_order(2, True) == [3, 0, 2, 1]


def test_string_sort_when_column_not_numeric():
    data = make()
    assert not data.is_numeric(1)
    assert data.sorted_order(1, False) == [0, 2, 1, 3]  # Bob, Carol, alice, dave


def test_filter_case_insensitive_partial_any_column():
    data = make()
    assert data.row_order(None, False, "AL") == [1]
    assert data.row_order(None, False, "1") == [0, 3]  # "1" と "10"、"1,000"
    assert data.row_order(2, True, "o") == [0, 2]  # Bob(10), Carol(9) を score 降順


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
