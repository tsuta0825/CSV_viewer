//! 列セット：優先列の並びに名前を付けて保存したもの。Python 版の column_sets.py に当たる。
//!
//! 名前と列名の一覧の組は、変化フィルタの除外リストにも使う（ファイルの format だけ違う）。

use serde::Serialize;
use serde_json::Value;

use crate::text::py_strip;

/// Ctrl+1〜Ctrl+9
pub const MAX_SHORTCUT_SETS: usize = 9;
pub const EXPORT_FORMAT: &str = "csv_viewer.column_sets";
pub const EXCLUDE_FORMAT: &str = "csv_viewer.exclude_sets";
pub const EXPORT_VERSION: u32 = 1;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, serde::Deserialize)]
pub struct ColumnSet {
    pub name: String,
    pub columns: Vec<String>,
}

impl ColumnSet {
    pub fn new(name: &str, columns: &[&str]) -> Self {
        Self { name: name.into(), columns: columns.iter().map(|c| c.to_string()).collect() }
    }
}

/// Python の str(値)。
fn py_str(value: &Value) -> String {
    match value {
        Value::String(s) => s.clone(),
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        other => other.to_string(),
    }
}

/// セットの配列（JSON の値）から読む。壊れた値や形の違う値は読み飛ばす。
pub fn sets_from_value(value: &Value) -> Vec<ColumnSet> {
    let Value::Array(entries) = value else { return vec![] };
    let mut sets = Vec::new();
    for entry in entries {
        let Value::Object(entry) = entry else { continue };
        let name = entry.get("name").map(py_str).unwrap_or_default();
        let name = py_strip(&name).to_owned();
        let columns = match entry.get("columns") {
            None => Some(vec![]),
            Some(Value::Array(columns)) => Some(columns.iter().map(py_str).collect()),
            Some(_) => None,
        };
        if let (false, Some(columns)) = (name.is_empty(), columns) {
            sets.push(ColumnSet { name, columns });
        }
    }
    sets
}

#[derive(Serialize)]
struct Export<'a> {
    format: &'a str,
    version: u32,
    sets: &'a [ColumnSet],
}

/// ファイルに書き出す JSON（人が読み書きしやすいよう改行・字下げ付き）。
pub fn export_text(sets: &[ColumnSet], export_format: &str) -> String {
    let payload = Export { format: export_format, version: EXPORT_VERSION, sets };
    serde_json::to_string_pretty(&payload).unwrap() + "\n"
}

/// エクスポートしたファイル、またはセットの配列だけの JSON を読む。
///
/// 同じ名前が何度も出てきたら最初のものを使う。label はエラーの文に入れる呼び名。
pub fn parse_import_text(text: &str, export_format: &str, label: &str) -> Result<Vec<ColumnSet>, String> {
    let value: Value =
        serde_json::from_str(text).map_err(|e| format!("JSON として読めません（{} 行目）", e.line()))?;
    let value = match value {
        Value::Object(object) => {
            match object.get("format") {
                None | Some(Value::Null) => {}
                Some(Value::String(f)) if f == export_format => {}
                Some(_) => return Err(format!("{label}のファイルではありません")),
            }
            object.get("sets").cloned().unwrap_or(Value::Null)
        }
        other => other,
    };
    if !value.is_array() {
        return Err(format!("{label}の一覧が見つかりません"));
    }
    let mut sets: Vec<ColumnSet> = Vec::new();
    for column_set in sets_from_value(&value) {
        if find_by_name(&sets, &column_set.name).is_none() {
            sets.push(column_set);
        }
    }
    if sets.is_empty() {
        return Err(format!("読み込める{label}がありません"));
    }
    Ok(sets)
}

pub fn conflicting_names(existing: &[ColumnSet], incoming: &[ColumnSet]) -> Vec<String> {
    incoming.iter().filter(|s| find_by_name(existing, &s.name).is_some()).map(|s| s.name.clone()).collect()
}

pub fn unique_name(sets: &[ColumnSet], name: &str) -> String {
    let mut number = 2;
    while find_by_name(sets, &format!("{name} ({number})")).is_some() {
        number += 1;
    }
    format!("{name} ({number})")
}

/// 取り込んだセットを足す。同じ名前は上書き（場所はそのまま）か、別名で末尾に追加。
pub fn merge_sets(existing: &[ColumnSet], incoming: &[ColumnSet], overwrite: bool) -> Vec<ColumnSet> {
    let mut result = existing.to_vec();
    for column_set in incoming {
        match find_by_name(&result, &column_set.name) {
            None => result.push(column_set.clone()),
            Some(index) if overwrite => result[index].columns = column_set.columns.clone(),
            Some(_) => {
                let name = unique_name(&result, &column_set.name);
                result.push(ColumnSet { name, columns: column_set.columns.clone() });
            }
        }
    }
    result
}

pub fn find_by_name(sets: &[ColumnSet], name: &str) -> Option<usize> {
    sets.iter().position(|s| s.name == name)
}

/// 今の優先列と同じ並びのセットがあれば、その番号（0 始まり）。
pub fn matching_set(sets: &[ColumnSet], priority: &[String]) -> Option<usize> {
    sets.iter().position(|s| s.columns == priority)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn export_then_import_round_trip() {
        let sets = vec![ColumnSet::new("請求", &["金額", "税"]), ColumnSet::new("空", &[])];
        let text = export_text(&sets, EXPORT_FORMAT);
        let value: Value = serde_json::from_str(&text).unwrap();
        assert_eq!(value["format"], "csv_viewer.column_sets");
        assert!(text.contains("請求"));
        assert_eq!(parse_import_text(&text, EXPORT_FORMAT, "列セット").unwrap(), sets);
    }

    #[test]
    fn export_text_matches_python_layout() {
        // Python の json.dumps(payload, ensure_ascii=False, indent=2) + "\n" と同じ
        let text = export_text(&[ColumnSet::new("請求", &["金額"]), ColumnSet::new("空", &[])], EXPORT_FORMAT);
        assert_eq!(
            text,
            "{\n  \"format\": \"csv_viewer.column_sets\",\n  \"version\": 1,\n  \"sets\": [\n    {\n      \"name\": \"請求\",\n      \"columns\": [\n        \"金額\"\n      ]\n    },\n    {\n      \"name\": \"空\",\n      \"columns\": []\n    }\n  ]\n}\n"
        );
    }

    #[test]
    fn import_accepts_bare_list_and_skips_bad_entries() {
        let text = r#"[{"name": "A", "columns": ["x"]}, {"name": ""}, 3, {"name": "A", "columns": ["y"]}]"#;
        assert_eq!(parse_import_text(text, EXPORT_FORMAT, "列セット").unwrap(), [ColumnSet::new("A", &["x"])]);
    }

    #[test]
    fn import_rejects_invalid() {
        for text in ["not json", r#"{"format": "other", "sets": []}"#, r#"{"sets": "x"}"#, "[]", r#"[{"name": ""}]"#] {
            assert!(parse_import_text(text, EXPORT_FORMAT, "列セット").is_err(), "{text}");
        }
    }

    #[test]
    fn export_import_uses_own_format() {
        let text = export_text(&[ColumnSet::new("毎回", &["tick"])], EXCLUDE_FORMAT);
        assert_eq!(parse_import_text(&text, EXCLUDE_FORMAT, "除外リスト").unwrap()[0].columns, ["tick"]);
        let other = export_text(&[ColumnSet::new("x", &[])], EXPORT_FORMAT);
        assert_eq!(parse_import_text(&other, EXCLUDE_FORMAT, "除外リスト").unwrap_err(), "除外リストのファイルではありません");
    }

    #[test]
    fn merge_overwrite_and_rename() {
        let existing = vec![ColumnSet::new("A", &["x"]), ColumnSet::new("B", &["y"]), ColumnSet::new("A (2)", &[])];
        let incoming = vec![ColumnSet::new("A", &["new"]), ColumnSet::new("C", &["z"])];
        assert_eq!(conflicting_names(&existing, &incoming), ["A"]);
        assert_eq!(
            merge_sets(&existing, &incoming, true),
            [ColumnSet::new("A", &["new"]), ColumnSet::new("B", &["y"]), ColumnSet::new("A (2)", &[]), ColumnSet::new("C", &["z"])]
        );
        let renamed = merge_sets(&existing, &incoming, false);
        let names: Vec<&str> = renamed.iter().map(|s| s.name.as_str()).collect();
        assert_eq!(names, ["A", "B", "A (2)", "A (3)", "C"]);
        assert_eq!(renamed[3].columns, ["new"]);
    }
}
