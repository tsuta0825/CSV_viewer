//! Python 版と同じ結果になるかを、Python 版で作った正解（tests/fixtures/*.json）と比べて確かめる。
//! 正解は Python 版の scripts/make_rust_fixtures.py で作った（Python 版は git のタグ python-final に残してある）。

use csv_viewer_core::loader::{decode_bytes, detect_delimiter, parse_text};
use csv_viewer_core::text::{is_blank, same_value, to_number};
use serde_json::Value;

fn fixture(name: &str) -> Value {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name);
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

fn python_float(repr: &str) -> f64 {
    match repr {
        "inf" => f64::INFINITY,
        "-inf" => f64::NEG_INFINITY,
        other => other.parse().unwrap(),
    }
}

#[test]
fn numbers_match_python() {
    let data = fixture("numbers.json");
    let mut failures = Vec::new();
    for case in data["numbers"].as_array().unwrap() {
        let text = case["text"].as_str().unwrap();
        let expected = case["number"].as_str().map(python_float);
        let got = to_number(text);
        if got.map(f64::to_bits) != expected.map(f64::to_bits) {
            failures.push(format!("to_number({text:?}) = {got:?}, Python は {expected:?}"));
        }
        if is_blank(text) != case["blank"].as_bool().unwrap() {
            failures.push(format!("is_blank({text:?})"));
        }
    }
    for pair in data["pairs"].as_array().unwrap() {
        let (a, b) = (pair[0].as_str().unwrap(), pair[1].as_str().unwrap());
        let expected = pair[2].as_bool().unwrap();
        if same_value(a, b) != expected {
            failures.push(format!("same_value({a:?}, {b:?}) は Python では {expected}"));
        }
    }
    assert!(failures.is_empty(), "{} 件違う:\n{}", failures.len(), failures[..failures.len().min(30)].join("\n"));
}

#[test]
fn csv_matches_python() {
    let data = fixture("csv.json");
    let mut failures = Vec::new();
    for case in data.as_array().unwrap() {
        let text = case["text"].as_str().unwrap();
        let delimiter = detect_delimiter(text);
        let expected_delimiter = case["delimiter"].as_str().unwrap().as_bytes()[0];
        if delimiter != expected_delimiter {
            failures.push(format!("区切り文字 {text:?}: {} / Python {}", delimiter as char, expected_delimiter as char));
            continue;
        }
        if case["rows"].is_null() {
            continue;
        }
        let (table, warnings) = parse_text(text, delimiter);
        let columns: Vec<String> = serde_json::from_value(case["columns"].clone()).unwrap();
        let rows: Vec<Vec<String>> = serde_json::from_value(case["rows"].clone()).unwrap();
        let expected_warnings: Vec<String> = serde_json::from_value(case["warnings"].clone()).unwrap();
        let got_rows: Vec<Vec<String>> = (0..table.row_count())
            .map(|r| (0..table.column_count()).map(|c| table.cell(r, c).to_owned()).collect())
            .collect();
        if table.columns != columns || got_rows != rows || warnings != expected_warnings {
            failures.push(format!(
                "{text:?}\n  Rust:   {:?} {got_rows:?} {warnings:?}\n  Python: {columns:?} {rows:?} {expected_warnings:?}",
                table.columns
            ));
        }
    }
    assert!(failures.is_empty(), "{} 件違う:\n{}", failures.len(), failures[..failures.len().min(15)].join("\n"));
}

#[test]
fn decode_matches_python() {
    let data = fixture("decode.json");
    let mut failures = Vec::new();
    for case in data.as_array().unwrap() {
        let hex = case["bytes"].as_str().unwrap();
        let bytes: Vec<u8> = (0..hex.len()).step_by(2).map(|i| u8::from_str_radix(&hex[i..i + 2], 16).unwrap()).collect();
        let (text, label, warnings) = decode_bytes(&bytes);
        let expected = (case["text"].as_str().unwrap(), case["label"].as_str().unwrap(), case["warned"].as_bool().unwrap());
        if (text.as_str(), label, !warnings.is_empty()) != expected {
            failures.push(format!("{hex}: Rust {:?} / Python {:?}", (text, label, !warnings.is_empty()), expected));
        }
    }
    assert!(failures.is_empty(), "{} 件違う:\n{}", failures.len(), failures[..failures.len().min(30)].join("\n"));
}
