//! Python 版 tests/test_table_data.py・test_change_filter.py・test_column_matching.py の表まわりの例。

use std::collections::BTreeSet;

use csv_viewer_core::table::{
    clean_header, compute_column_order, duplicate_name_warning, find_column, show_column_name, Grid, Table,
};
use csv_viewer_core::text::{same_value, to_number};

fn table(raw: &[&[&str]], column_count: usize) -> Table {
    let rows: Vec<Vec<&str>> = raw.iter().map(|r| r.to_vec()).collect();
    Table::from_rows(&rows, column_count)
}

fn strings(names: &[&str]) -> Vec<String> {
    names.iter().map(|s| s.to_string()).collect()
}

const RAW: &[&[&str]] = &[
    &["id", "name", "score"],
    &["1", "Bob", "10"],
    &["2", "alice", ""],
    &["3", "Carol", "9"],
    &["4", "dave", "1,000"],
];

#[test]
fn first_row_is_header() {
    let t = table(RAW, 3);
    assert_eq!(t.columns, ["id", "name", "score"]);
    assert_eq!(t.row_count(), 4);
}

#[test]
fn blank_or_missing_header_name_gets_default() {
    let t = table(&[&["a", " ", "c", ""], &["1", "2", "3", "4", "5"]], 5);
    assert_eq!(t.columns, ["a", "列2", "c", "列4", "列5"]);
}

#[test]
fn empty_file() {
    let t = table(&[], 0);
    assert!(t.columns.is_empty() && t.row_count() == 0);
    assert!(t.row_order(Some(&[])).is_empty());
}

#[test]
fn to_number_examples() {
    assert_eq!(to_number(" 1,234.5 "), Some(1234.5));
    assert_eq!(to_number("-3e2"), Some(-300.0));
    for text in ["", "abc", "nan", "inf", "1_000", "1.2.3"] {
        assert_eq!(to_number(text), None, "{text}");
    }
}

#[test]
fn numeric_column_detection() {
    let t = table(RAW, 3);
    assert!(t.is_numeric(2)); // 空欄と "1,000" があっても数値の列
    assert!(!t.is_numeric(1));
}

#[test]
fn row_order_without_change_filter_is_file_order() {
    assert_eq!(table(RAW, 3).row_order(None), [0, 1, 2, 3]);
}

#[test]
fn column_order_fixed_then_priority_then_rest() {
    let columns = strings(&["a", "b", "c", "d", "e", "f"]);
    assert_eq!(compute_column_order(&columns, &[], false), [0, 1, 2, 3, 4, 5]);
    assert_eq!(compute_column_order(&columns, &strings(&["f", "d"]), false), [0, 1, 2, 5, 3, 4]);
    assert_eq!(compute_column_order(&columns, &strings(&["b", "zzz", "e", "e"]), false), [0, 1, 2, 4, 3, 5]);
    assert_eq!(compute_column_order(&strings(&["a", "b"]), &strings(&["b"]), false), [0, 1]);
    assert_eq!(compute_column_order(&columns, &strings(&["e", "x"]), true), [0, 1, 2, 4]);
    assert_eq!(compute_column_order(&columns, &[], true), [0, 1, 2]);
}

// 先頭 3 列（no・time・label）は固定列。tick は毎行変わる。
const CHANGES: &[&[&str]] = &[
    &["no", "time", "label", "tick", "speed", "mode", "note"],
    &["1", "t1", "a", "100", "1,000", "ON", ""],
    &["2", "t2", "b", "101", "1000", "ON", ""],
    &["3", "t3", "c", "102", "1000.0", "OFF", ""],
    &["4", "t4", "d", "103", "1000", "OFF", ""],
    &["5", "t5", "e", "104", "1200", "OFF", "x"],
    &["6", "t6", "f", "105", "1200", "OFF", ""],
];

fn positions(flags: &[u8]) -> BTreeSet<usize> {
    flags.iter().enumerate().filter(|(_, &f)| f != 0).map(|(i, _)| i).collect()
}

#[test]
fn same_value_numbers_and_blank() {
    assert!(same_value("1,000", "1000"));
    assert!(same_value("1.0", "1"));
    assert!(same_value(" 5", "5"));
    assert!(same_value("01", "1"));
    assert!(!same_value("12", "21"));
    assert!(!same_value("", "0"));
    assert!(!same_value("ON", "on"));
    assert!(!same_value("", "x"));
}

#[test]
fn column_changes_and_rate() {
    let t = table(CHANGES, 7);
    assert_eq!(positions(&t.changed_flags(3)), BTreeSet::from([1, 2, 3, 4, 5]));
    assert_eq!(positions(&t.changed_flags(4)), BTreeSet::from([4]));
    assert_eq!(positions(&t.changed_flags(5)), BTreeSet::from([2]));
    assert_eq!(positions(&t.changed_flags(6)), BTreeSet::from([4, 5]));
    assert_eq!(t.change_rate(3), 1.0);
    assert!((t.change_rate(4) - 0.2).abs() < 1e-12);
}

#[test]
fn compared_columns_skip_fixed_and_excluded() {
    let t = table(CHANGES, 7);
    assert_eq!(t.compared_columns([]), [3, 4, 5, 6]);
    assert_eq!(t.compared_columns(["tick", "missing"]), [4, 5, 6]);
}

#[test]
fn row_order_with_change_filter() {
    let t = table(CHANGES, 7);
    assert_eq!(t.row_order(Some(&t.compared_columns([]))), [0, 1, 2, 3, 4, 5]);
    assert_eq!(t.row_order(Some(&t.compared_columns(["tick"]))), [0, 2, 4, 5]);
    assert_eq!(t.row_order(Some(&t.compared_columns(["tick", "speed", "mode", "note"]))), [0]);
}

#[test]
fn short_tables() {
    let one = table(&[&["a", "b", "c", "d"], &["1", "2", "3", "4"]], 4);
    assert_eq!(one.row_order(Some(&one.compared_columns([]))), [0]);
    assert_eq!(one.change_rate(3), 0.0);
}

#[test]
fn clean_header_keeps_names_as_they_are() {
    assert_eq!(clean_header(&strings(&[" date", "name　", "  ", "x"]), 5), [" date", "name　", "列3", "x", "列5"]);
    assert_eq!(table(&[&[" date ", "id"], &["1", "2"]], 2).columns, [" date ", "id"]);
}

#[test]
fn find_column_is_exact() {
    let columns = strings(&["Date", "date", " date", "id"]);
    assert_eq!(find_column(&columns, "date"), Some(1));
    assert_eq!(find_column(&columns, "Date"), Some(0));
    assert_eq!(find_column(&columns, " date"), Some(2));
    assert_eq!(find_column(&columns, "DATE"), None);
    assert_eq!(find_column(&columns, " id "), None);
    assert_eq!(find_column(&strings(&["a", "a"]), "a"), Some(0));
}

#[test]
fn duplicate_name_warning_only_for_identical_names() {
    assert_eq!(duplicate_name_warning(&strings(&["Date", "date", " date"])), None);
    assert_eq!(
        duplicate_name_warning(&strings(&["date", "id", "date", " x", " x"])).unwrap(),
        "同じ名前の列があります（左の列を使います）: date、\" x\""
    );
    assert_eq!(show_column_name(" x"), "\" x\"");
    assert_eq!(show_column_name("x"), "x");
}

#[test]
fn every_feature_uses_exact_names() {
    let t = table(&[&["no", "time", "label", "Speed", "speed", "MODE"], &["1", "a", "b", "10", "11", "ON"]], 6);
    assert_eq!(compute_column_order(&t.columns, &strings(&["speed"]), false), [0, 1, 2, 4, 3, 5]);
    assert_eq!(compute_column_order(&t.columns, &strings(&["mode"]), false), [0, 1, 2, 3, 4, 5]);
    assert_eq!(t.compared_columns(["speed", "Mode"]), [3, 5]);
}
