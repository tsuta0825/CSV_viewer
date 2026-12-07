//! 試験パターンの取り込みが Python 版と同じ結果になるか。
//! xlsm と期待値は Python 版の scripts/make_pattern_fixtures.py で作った（Python 版は git のタグ python-final に残してある）。

use std::path::Path;

use csv_viewer_core::pattern_import::{load_pattern, PatternSettings, SpecialColumn};
use serde_json::{json, Value};

fn settings_of(value: &Value) -> PatternSettings {
    let text = |key: &str| value[key].as_str().unwrap().to_owned();
    PatternSettings {
        sheet: text("sheet"),
        time_cell: text("time_cell"),
        column_cell: text("column_cell"),
        time_column: String::new(),
        color: text("color"),
        special: value["special"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| SpecialColumn {
                column: s["column"].as_str().unwrap().into(),
                colors: s["colors"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|c| (c[0].as_str().unwrap().into(), c[1].as_str().unwrap().into()))
                    .collect(),
            })
            .collect(),
    }
}

#[test]
fn pattern_import_matches_python() {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/patterns");
    let cases: Vec<Value> = serde_json::from_str(&std::fs::read_to_string(dir.join("expected.json")).unwrap()).unwrap();
    for case in &cases {
        let file = case["file"].as_str().unwrap();
        let settings = settings_of(&case["settings"]);
        let expected = &case["result"];
        let actual = match load_pattern(&dir.join(file), &settings) {
            Err(error) => json!({ "error": error }),
            Ok(pattern) => {
                let mut values = serde_json::Map::new();
                for (name, found) in &pattern.values {
                    values.insert(name.clone(), found.iter().map(|(t, k)| json!([t, k])).collect());
                }
                let colors = pattern.time_colors(&settings);
                // Python の dict は時刻を初めて出てきた順に持つ
                let mut seen = std::collections::HashSet::new();
                let time_colors: Vec<Value> =
                    pattern.times.iter().filter(|t| seen.insert(**t)).map(|t| json!([t, colors[t]])).collect();
                json!({
                    "columns": pattern.columns,
                    "times": pattern.times,
                    "warnings": pattern.warnings,
                    "values": values,
                    "time_colors": time_colors,
                    "summary": pattern.special_summary(&settings),
                })
            }
        };
        if file == "broken.xlsm" {
            // 壊れたファイルの理由の文はライブラリによって違う
            let error = actual["error"].as_str().unwrap();
            assert!(error.starts_with("broken.xlsm を開けませんでした: "), "{error}");
            continue;
        }
        assert_eq!(&actual, expected, "{file} {}", case["settings"]);
    }
}
