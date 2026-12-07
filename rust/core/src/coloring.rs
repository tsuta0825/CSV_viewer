//! 行の色分けルール。Python 版の coloring.py に当たる。
//!
//! 1 つのルールは複数の条件を持ち、すべてを満たした行（AND）にルールの色をつける。
//! match_any のルールは、どれか 1 つを満たした行（OR）に色をつける（Rust 版だけ）。
//! ルールは上にあるものほど優先する。条件の列がないファイルでは、そのルールを使わない。

use crate::table::{find_column, Grid};
#[cfg(test)]
use crate::table::Table;
use crate::text::{casefold, is_blank, py_strip, to_number};

/// (演算子, 表示名, 値の数)
pub const OPERATORS: &[(&str, &str, usize)] = &[
    ("equals", "と等しい", 1),
    ("not_equals", "と等しくない", 1), // Rust 版だけ（Python 版はこの条件を読み飛ばす）
    ("contains", "を含む", 1),
    ("startswith", "で始まる", 1),
    ("empty", "が空欄", 0),
    ("not_empty", "が空欄でない", 0),
    ("gt", "より大きい（数値）", 1),
    ("ge", "以上（数値）", 1),
    ("lt", "より小さい（数値）", 1),
    ("le", "以下（数値）", 1),
    ("num_eq", "と等しい（数値）", 1),
    ("between", "以上〜以下（数値）", 2),
];

pub fn operator_label(op: &str) -> Option<&'static str> {
    OPERATORS.iter().find(|(o, _, _)| *o == op).map(|(_, label, _)| *label)
}

fn operator_value_count(op: &str) -> usize {
    OPERATORS.iter().find(|(o, _, _)| *o == op).map(|(_, _, n)| *n).unwrap_or(1)
}

#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct Condition {
    pub column: String,
    pub op: String,
    pub value: String,
    pub value2: String,
}

impl Condition {
    pub fn new(column: &str, op: &str, value: &str, value2: &str) -> Self {
        Self { column: column.into(), op: op.into(), value: value.into(), value2: value2.into() }
    }

    pub fn describe(&self) -> String {
        let label = operator_label(&self.op).unwrap_or(&self.op);
        match operator_value_count(&self.op) {
            0 => format!("{} {label}", self.column),
            2 => format!("{} が {}〜{}", self.column, self.value, self.value2),
            _ => format!("{} が {} {label}", self.column, self.value),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct ColorRule {
    pub name: String,
    /// "#rrggbb"
    pub color: String,
    pub conditions: Vec<Condition>,
    pub enabled: bool,
    /// true なら条件のどれかを満たした行（OR）、false ならすべてを満たした行（AND）。
    /// 設定ファイルでは match = "any"（Python 版はこの項目を読み飛ばすので AND になる）。
    #[serde(default)]
    pub match_any: bool,
}

impl ColorRule {
    pub fn describe(&self) -> String {
        if self.conditions.is_empty() {
            return "（条件なし）".into();
        }
        let joiner = if self.match_any { " または " } else { " かつ " };
        self.conditions.iter().map(Condition::describe).collect::<Vec<_>>().join(joiner)
    }
}

/// 条件 1 つを、行に当てはめられる形にしたもの。
#[derive(Debug, Clone)]
enum Predicate {
    Empty(usize),
    NotEmpty(usize),
    Equals(usize, String),
    NotEquals(usize, String),
    Contains(usize, String),
    StartsWith(usize, String),
    Number(usize, NumberTest),
}

#[derive(Debug, Clone, Copy)]
enum NumberTest {
    Gt(f64),
    Ge(f64),
    Lt(f64),
    Le(f64),
    Eq(f64),
    Between(f64, f64),
}

impl Predicate {
    fn new(index: usize, condition: &Condition) -> Option<Self> {
        let op = condition.op.as_str();
        match op {
            "empty" => return Some(Self::Empty(index)),
            "not_empty" => return Some(Self::NotEmpty(index)),
            _ => {}
        }
        let text = casefold(py_strip(&condition.value));
        match op {
            "equals" => return Some(Self::Equals(index, text)),
            "not_equals" => return Some(Self::NotEquals(index, text)),
            "contains" => return Some(Self::Contains(index, text)),
            "startswith" => return Some(Self::StartsWith(index, text)),
            _ => {}
        }
        let low = to_number(&condition.value);
        let test = if op == "between" {
            NumberTest::Between(low?, to_number(&condition.value2)?)
        } else {
            let low = low?;
            match op {
                "gt" => NumberTest::Gt(low),
                "ge" => NumberTest::Ge(low),
                "lt" => NumberTest::Lt(low),
                "le" => NumberTest::Le(low),
                "num_eq" => NumberTest::Eq(low),
                _ => return None,
            }
        };
        Some(Self::Number(index, test))
    }

    fn test<G: Grid + ?Sized>(&self, table: &G, row: usize) -> bool {
        match self {
            Self::Empty(i) => is_blank(table.cell(row, *i)),
            Self::NotEmpty(i) => !is_blank(table.cell(row, *i)),
            Self::Equals(i, text) => casefold(py_strip(table.cell(row, *i))) == *text,
            Self::NotEquals(i, text) => casefold(py_strip(table.cell(row, *i))) != *text,
            Self::Contains(i, text) => casefold(table.cell(row, *i)).contains(text.as_str()),
            Self::StartsWith(i, text) => casefold(py_strip(table.cell(row, *i))).starts_with(text.as_str()),
            Self::Number(i, test) => {
                let Some(n) = to_number(table.cell(row, *i)) else { return false };
                match *test {
                    NumberTest::Gt(low) => n > low,
                    NumberTest::Ge(low) => n >= low,
                    NumberTest::Lt(low) => n < low,
                    NumberTest::Le(low) => n <= low,
                    NumberTest::Eq(low) => n == low,
                    NumberTest::Between(low, high) => low <= n && n <= high,
                }
            }
        }
    }
}

/// このファイルで使えるルールの、元の並びでの番号と条件。
///
/// 使わないルール: オフのもの、条件がないもの、条件の列がこのファイルにないもの、
/// 数値の条件で値が数値として読めないもの。
fn compile_rules(rules: &[ColorRule], columns: &[String]) -> Vec<(usize, bool, Vec<Predicate>)> {
    let mut compiled = Vec::new();
    'rules: for (number, rule) in rules.iter().enumerate() {
        if !rule.enabled || rule.conditions.is_empty() {
            continue;
        }
        let mut predicates = Vec::new();
        for condition in &rule.conditions {
            let Some(index) = find_column(columns, &condition.column) else { continue 'rules };
            let Some(predicate) = Predicate::new(index, condition) else { continue 'rules };
            predicates.push(predicate);
        }
        compiled.push((number, rule.match_any, predicates));
    }
    compiled
}

/// このファイルで使えるルールの数（Python 版の len(compile_rules(...))）。
pub fn usable_rule_count(rules: &[ColorRule], columns: &[String]) -> usize {
    compile_rules(rules, columns).len()
}

/// 元の行番号ごとに、当てはまった一番上のルールの番号（rules の中の位置。なければ None）。
pub fn evaluate_rules<G: Grid + ?Sized>(table: &G, rules: &[ColorRule]) -> Vec<Option<usize>> {
    let compiled = compile_rules(rules, table.columns());
    (0..table.row_count())
        .map(|row| {
            compiled
                .iter()
                .find(|(_, any, predicates)| {
                    if *any {
                        predicates.iter().any(|p| p.test(table, row))
                    } else {
                        predicates.iter().all(|p| p.test(table, row))
                    }
                })
                .map(|(number, _, _)| *number)
        })
        .collect()
}

/// 背景色の上で読みやすい文字色（黒か白）。
pub fn text_color_for(background: &str) -> &'static str {
    let value = background.trim_start_matches('#');
    let channel = |i: usize| value.get(i..i + 2).and_then(|s| u8::from_str_radix(s, 16).ok());
    match (channel(0), channel(2), channel(4)) {
        (Some(r), Some(g), Some(b)) => {
            if 0.299 * r as f64 + 0.587 * g as f64 + 0.114 * b as f64 > 150.0 {
                "#000000"
            } else {
                "#ffffff"
            }
        }
        _ => "#000000",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn table() -> Table {
        let raw: Vec<Vec<&str>> = vec![
            vec!["ID", "都市", "金額", "ステータス", "メモ"],
            vec!["1", "大阪", "120,000", "キャンセル", ""],
            vec!["2", "東京", "80000", "完了", "急ぎ"],
            vec!["3", "大阪", "50000", "完了", "VIP 対応"],
            vec!["4", "Osaka", "abc", "保留", ""],
        ];
        Table::from_rows(&raw, 5)
    }

    fn rule(color: &str, conditions: Vec<Condition>, enabled: bool) -> ColorRule {
        ColorRule { name: color.into(), color: color.into(), conditions, enabled, match_any: false }
    }

    fn colors(rules: &[ColorRule]) -> Vec<Option<String>> {
        evaluate_rules(&table(), rules).into_iter().map(|i| i.map(|i| rules[i].color.clone())).collect()
    }

    fn one(color: &str, column: &str, op: &str, value: &str, value2: &str) -> Vec<Option<String>> {
        colors(&[rule(color, vec![Condition::new(column, op, value, value2)], true)])
    }

    fn expect(values: [Option<&str>; 4]) -> Vec<Option<String>> {
        values.iter().map(|v| v.map(String::from)).collect()
    }

    const A: Option<&str> = Some("#a");

    #[test]
    fn string_operators_case_insensitive() {
        assert_eq!(one("#a", "都市", "equals", " 大阪 ", ""), expect([A, None, A, None]));
        // 等しくない: equals のちょうど反対（空欄の行も当てはまる）
        assert_eq!(one("#a", "都市", "not_equals", " 大阪 ", ""), expect([None, A, None, A]));
        assert_eq!(one("#a", "メモ", "not_equals", "", ""), expect([None, A, A, None]));
        assert_eq!(Condition::new("都市", "not_equals", "大阪", "").describe(), "都市 が 大阪 と等しくない");
        assert_eq!(one("#a", "メモ", "contains", "vip", ""), expect([None, None, A, None]));
        assert_eq!(one("#a", "都市", "startswith", "os", ""), expect([None, None, None, A]));
        assert_eq!(one("#a", "メモ", "empty", "", ""), expect([A, None, None, A]));
        assert_eq!(one("#a", "メモ", "not_empty", "", ""), expect([None, A, A, None]));
    }

    #[test]
    fn numeric_operators_skip_non_numbers() {
        assert_eq!(one("#a", "金額", "ge", "80,000", ""), expect([A, A, None, None]));
        assert_eq!(one("#a", "金額", "lt", "80000", ""), expect([None, None, A, None]));
        assert_eq!(one("#a", "金額", "between", "50000", "100000"), expect([None, A, A, None]));
        assert_eq!(one("#a", "金額", "num_eq", "120000", ""), expect([A, None, None, None]));
    }

    #[test]
    fn and_conditions_and_priority() {
        let rules = [
            rule("#red", vec![Condition::new("都市", "equals", "大阪", ""), Condition::new("金額", "ge", "100000", "")], true),
            rule("#blue", vec![Condition::new("ステータス", "equals", "完了", "")], true),
            rule("#gray", vec![Condition::new("ID", "not_empty", "", "")], true),
        ];
        assert_eq!(colors(&rules), expect([Some("#red"), Some("#blue"), Some("#blue"), Some("#gray")]));
    }

    #[test]
    fn any_rule_matches_one_of_the_conditions() {
        let conditions = vec![Condition::new("都市", "equals", "東京", ""), Condition::new("ステータス", "equals", "保留", "")];
        let any = ColorRule { match_any: true, ..rule("#a", conditions.clone(), true) };
        assert_eq!(colors(&[any.clone()]), expect([None, A, None, A]));
        assert_eq!(any.describe(), "都市 が 東京 と等しい または ステータス が 保留 と等しい");
        // AND なら両方を満たす行はない
        assert_eq!(colors(&[rule("#a", conditions, true)]), expect([None, None, None, None]));
        // OR でも、ない列の条件があればルールを使わない（AND と同じ決まり）
        let missing = ColorRule {
            match_any: true,
            ..rule("#a", vec![Condition::new("都市", "equals", "東京", ""), Condition::new("ない列", "empty", "", "")], true)
        };
        assert_eq!(colors(&[missing]), expect([None, None, None, None]));
    }

    #[test]
    fn rules_that_cannot_apply_are_skipped() {
        let rules = [
            rule("#off", vec![Condition::new("ID", "not_empty", "", "")], false),
            rule("#missing", vec![Condition::new("ない列", "empty", "", "")], true),
            rule("#bad", vec![Condition::new("金額", "gt", "たくさん", "")], true),
            rule("#none", vec![], true),
            rule("#ok", vec![Condition::new("ステータス", "equals", "保留", "")], true),
        ];
        assert_eq!(colors(&rules), expect([None, None, None, Some("#ok")]));
    }

    #[test]
    fn exact_column_names() {
        let raw: Vec<Vec<&str>> = vec![vec!["no", "time", "label", "Speed", "speed", "MODE"], vec!["1", "a", "b", "10", "11", "ON"]];
        let t = Table::from_rows(&raw, 6);
        let lower = [rule("#r", vec![Condition::new("mode", "equals", "on", "")], true)];
        assert_eq!(usable_rule_count(&lower, &t.columns), 0);
        let upper = [rule("#r", vec![Condition::new("MODE", "equals", "on", "")], true)];
        assert_eq!(usable_rule_count(&upper, &t.columns), 1);
    }

    #[test]
    fn text_color_contrast() {
        assert_eq!(text_color_for("#ffff00"), "#000000");
        assert_eq!(text_color_for("#202060"), "#ffffff");
        assert_eq!(text_color_for("broken"), "#000000");
    }

    #[test]
    fn casefold_like_python() {
        assert_eq!(casefold("Straße"), "strasse");
        assert_eq!(casefold("ＡＢＣ"), "ａｂｃ");
    }
}
