//! 列の日本語名：C のソースから読み取る・覚える・CSV に書き出す。Python 版の column_names.py に当たる。
//!
//! C のソースでは、次のような構造体の配列から「列名」と「日本語名」を拾う。
//!
//! ```c
//! ValueInfo OutputWrapper[] = {
//!     {AAA, BBB, CCC, DDD, EEE, FFF, GGG, "列名", "日本語名", ...},
//! };
//! ```
//!
//! 型名・配列名・何番目の要素を使うかは設定（csv_viewer.toml の [c_source]）で変えられる。

use std::collections::HashMap;
use std::path::Path;

use crate::loader::decode_bytes;
use crate::pycsv::{self, Sink};
use crate::text::{casefold, is_py_space, py_strip};

pub const DEFAULT_STRUCT_TYPE: &str = "ValueInfo";
pub const DEFAULT_ARRAY_NAME: &str = "OutputWrapper";
pub const DEFAULT_COLUMN_FIELD: usize = 8; // 1 始まり
pub const DEFAULT_JAPANESE_FIELD: usize = 9;

/// C のソースのどこから名前を拾うか。
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CSourceSpec {
    pub struct_type: String,
    pub array_name: String,
    /// 列名が要素の何番目か（1 始まり）
    pub column_field: usize,
    /// 日本語名が要素の何番目か（1 始まり）
    pub japanese_field: usize,
}

impl Default for CSourceSpec {
    fn default() -> Self {
        Self {
            struct_type: DEFAULT_STRUCT_TYPE.into(),
            array_name: DEFAULT_ARRAY_NAME.into(),
            column_field: DEFAULT_COLUMN_FIELD,
            japanese_field: DEFAULT_JAPANESE_FIELD,
        }
    }
}

pub type Entry = (String, String);

/// 列名 → 日本語名。並びは読み込んだファイルの順。
#[derive(Debug, Clone, Default)]
pub struct ColumnNames {
    pub entries: Vec<Entry>,
    exact: HashMap<String, String>,
    folded: HashMap<String, String>,
}

impl ColumnNames {
    pub fn new(entries: Vec<Entry>) -> Self {
        let mut exact = HashMap::new();
        let mut folded = HashMap::new();
        for (column, japanese) in &entries {
            exact.entry(column.clone()).or_insert_with(|| japanese.clone()); // 同じ列名は最初のもの
            folded.entry(casefold(column)).or_insert_with(|| japanese.clone());
        }
        Self { entries, exact, folded }
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// 日本語名。完全一致 → 大文字小文字を区別しない一致の順に探す。なければ空文字。
    pub fn lookup(&self, column: &str) -> &str {
        self.exact
            .get(column)
            .or_else(|| self.folded.get(&casefold(column)))
            .map(String::as_str)
            .unwrap_or("")
    }

    pub fn as_map(&self) -> &HashMap<String, String> {
        &self.exact
    }
}

// ---- C のソースを読む（Python 版と同じく文字の位置で処理する） ----

fn starts_with_at(text: &[char], i: usize, pattern: &str) -> bool {
    let mut j = i;
    for ch in pattern.chars() {
        if text.get(j) != Some(&ch) {
            return false;
        }
        j += 1;
    }
    true
}

fn find_from(text: &[char], start: usize, pattern: &str) -> Option<usize> {
    (start..text.len()).find(|&i| starts_with_at(text, i, pattern))
}

/// // と /* */ のコメントを空白にする（文字列・文字定数の中はそのまま）。
pub fn strip_comments(text: &str) -> String {
    let text: Vec<char> = text.chars().collect();
    let n = text.len();
    let mut out = String::with_capacity(n);
    let mut i = 0;
    while i < n {
        let ch = text[i];
        if ch == '"' || ch == '\'' {
            let mut j = i + 1;
            while j < n && text[j] != ch && text[j] != '\n' {
                j += if text[j] == '\\' { 2 } else { 1 };
            }
            out.extend(&text[i..(j + 1).min(n)]);
            i = j + 1;
        } else if starts_with_at(&text, i, "//") {
            i = find_from(&text, i, "\n").unwrap_or(n);
        } else if starts_with_at(&text, i, "/*") {
            let end = find_from(&text, i + 2, "*/").map(|j| j + 2).unwrap_or(n);
            let newlines = text[i..end].iter().filter(|&&c| c == '\n').count();
            // 行番号がずれないように、改行は残す
            if newlines > 0 {
                out.extend(std::iter::repeat('\n').take(newlines));
            } else {
                out.push(' ');
            }
            i = end;
        } else {
            out.push(ch);
            i += 1;
        }
    }
    out
}

/// text[i] が引用符のとき、その文字列・文字定数の直後の位置を返す。
fn skip_string(text: &[char], i: usize) -> usize {
    let quote = text[i];
    let mut j = i + 1;
    while j < text.len() && text[j] != quote {
        j += if text[j] == '\\' { 2 } else { 1 };
    }
    j + 1
}

/// text[start] の '{' に対応する '}' の位置。
fn matching_brace(text: &[char], start: usize) -> Result<usize, String> {
    let mut depth = 0i64;
    let mut i = start;
    while i < text.len() {
        let ch = text[i];
        if ch == '"' || ch == '\'' {
            i = skip_string(text, i);
            continue;
        }
        if ch == '{' {
            depth += 1;
        } else if ch == '}' {
            depth -= 1;
            if depth == 0 {
                return Ok(i);
            }
        }
        i += 1;
    }
    Err("配列の { に対応する } が見つかりません".into())
}

/// カンマで区切る。() {} [] の中と文字列の中のカンマでは区切らない。
pub fn split_top_level(text: &str) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    let mut parts = Vec::new();
    let mut depth = 0i64;
    let mut start = 0;
    let mut i = 0;
    let piece = |a: usize, b: usize| py_strip(&chars[a.min(chars.len())..b.min(chars.len())].iter().collect::<String>()).to_owned();
    while i < chars.len() {
        let ch = chars[i];
        if ch == '"' || ch == '\'' {
            i = skip_string(&chars, i);
            continue;
        }
        match ch {
            '(' | '{' | '[' => depth += 1,
            ')' | '}' | ']' => depth -= 1,
            ',' if depth == 0 => {
                parts.push(piece(start, i));
                start = i + 1;
            }
            _ => {}
        }
        i += 1;
    }
    let last = piece(start, chars.len());
    if !last.is_empty() {
        parts.push(last);
    }
    parts
}

fn unescape(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    let mut chars = value.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\\' {
            match chars.peek() {
                Some(&next) if next != '\n' => {
                    chars.next();
                    out.push(match next {
                        'n' => '\n',
                        't' => '\t',
                        'r' => '\r',
                        '0' => '\0',
                        other => other, // \\ \" \' とそれ以外はその文字
                    });
                }
                _ => out.push(ch),
            }
        } else {
            out.push(ch);
        }
    }
    out
}

/// 要素が "..." の文字列ならその中身、そうでなければ None（Python 版の正規表現 "((?:[^"\\\n]|\\.)*)" と同じ）。
pub fn string_value(field_text: &str) -> Option<String> {
    let text: Vec<char> = py_strip(field_text).chars().collect();
    if text.len() < 2 || text[0] != '"' || text[text.len() - 1] != '"' {
        return None;
    }
    let inner = &text[1..text.len() - 1];
    let mut i = 0;
    while i < inner.len() {
        match inner[i] {
            '"' | '\n' => return None,
            '\\' => {
                if i + 1 >= inner.len() || inner[i + 1] == '\n' {
                    return None;
                }
                i += 2;
            }
            _ => i += 1,
        }
    }
    Some(unescape(&inner.iter().collect::<String>()))
}

fn is_word(ch: char) -> bool {
    ch.is_alphanumeric() || ch == '_'
}

/// 配列の初期化子（一番外側の { } の中身）を返す。
pub fn find_array_body(text: &str, spec: &CSourceSpec) -> Result<String, String> {
    let chars: Vec<char> = text.chars().collect();
    let not_found =
        || format!("「{} {}[] = {{ ... }}」の形の配列が見つかりません", spec.struct_type, spec.array_name);
    let mut from = 0;
    while let Some(i) = find_from(&chars, from, &spec.struct_type) {
        from = i + 1;
        if i > 0 && is_word(chars[i - 1]) && chars.get(i).is_some_and(|&c| is_word(c)) {
            continue; // \b: 単語の途中から始まっている
        }
        // \s+ 配列名 \s* [ ... ] \s* = \s* {
        let mut j = i + spec.struct_type.chars().count();
        let spaces = |j: &mut usize| {
            let start = *j;
            while *j < chars.len() && is_py_space(chars[*j]) {
                *j += 1;
            }
            *j - start
        };
        if spaces(&mut j) == 0 || !starts_with_at(&chars, j, &spec.array_name) {
            continue;
        }
        j += spec.array_name.chars().count();
        spaces(&mut j);
        if chars.get(j) != Some(&'[') {
            continue;
        }
        while j < chars.len() && chars[j] != ']' {
            j += 1;
        }
        if j >= chars.len() {
            continue;
        }
        j += 1;
        spaces(&mut j);
        if chars.get(j) != Some(&'=') {
            continue;
        }
        j += 1;
        spaces(&mut j);
        if chars.get(j) != Some(&'{') {
            continue;
        }
        let end = matching_brace(&chars, j)?;
        return Ok(chars[j + 1..end].iter().collect());
    }
    Err(not_found())
}

/// C のソースから (列名, 日本語名) の一覧を作る。列名や日本語名が文字列でない要素は読み飛ばす。
pub fn parse_c_source(text: &str, spec: &CSourceSpec) -> Result<Vec<Entry>, String> {
    if spec.column_field < 1 || spec.japanese_field < 1 {
        return Err("何番目の要素かは 1 以上で指定してください".into());
    }
    let body = find_array_body(&strip_comments(text), spec)?;
    let mut entries = Vec::new();
    for element in split_top_level(&body) {
        if !(element.starts_with('{') && element.ends_with('}')) || element.chars().count() < 2 {
            continue;
        }
        let inner = &element[1..element.len() - 1];
        let fields = split_top_level(inner);
        if fields.len() < spec.column_field.max(spec.japanese_field) {
            continue;
        }
        let column = string_value(&fields[spec.column_field - 1]);
        let japanese = string_value(&fields[spec.japanese_field - 1]);
        if let (Some(column), Some(japanese)) = (column, japanese) {
            if !py_strip(&column).is_empty() {
                entries.push((column, japanese));
            }
        }
    }
    if entries.is_empty() {
        return Err(format!(
            "配列 {} の中に、{} 番目と {} 番目が \"...\" の文字列になっている要素がありません",
            spec.array_name, spec.column_field, spec.japanese_field
        ));
    }
    Ok(entries)
}

fn read_text(path: &Path) -> Result<String, String> {
    let data = std::fs::read(path).map_err(|e| format!("ファイルを開けません: {e}"))?;
    Ok(decode_bytes(&data).0)
}

/// ファイルを読み、文字コードは UTF-8 → Shift_JIS の順に判定する。
pub fn load_c_source(path: &Path, spec: &CSourceSpec) -> Result<Vec<Entry>, String> {
    parse_c_source(&read_text(path)?, spec)
}

// ---- 日本語名の CSV ----

pub const CSV_HEADER: [&str; 2] = ["列名", "日本語名"];

/// 列名と日本語名の CSV（見出しつき、改行は CRLF）。
pub fn names_to_csv(entries: &[Entry]) -> String {
    let mut out = pycsv::write_row(&CSV_HEADER);
    for (column, japanese) in entries {
        out.push_str(&pycsv::write_row(&[column.as_str(), japanese.as_str()]));
    }
    out
}

struct RowsSink {
    rows: Vec<Vec<String>>,
    row: Vec<String>,
    field: Vec<u8>,
}

impl Sink for RowsSink {
    fn field_bytes(&mut self, bytes: &[u8]) {
        self.field.extend_from_slice(bytes);
    }
    fn save_field(&mut self) {
        self.row.push(String::from_utf8(std::mem::take(&mut self.field)).unwrap_or_default());
    }
    fn end_record(&mut self, _field_count: usize) -> bool {
        self.rows.push(std::mem::take(&mut self.row));
        true
    }
}

/// CSV を行のリストにする（Python の list(csv.reader(...)) と同じ。空行は [] になる）。
pub fn read_rows(text: &str) -> Vec<Vec<String>> {
    let mut sink = RowsSink { rows: Vec::new(), row: Vec::new(), field: Vec::new() };
    pycsv::parse(text, b',', &mut sink);
    sink.rows
}

/// 1 列目が列名、2 列目が日本語名。1 行目が見出し（列名,日本語名）なら読み飛ばす。
pub fn names_from_csv(text: &str) -> Result<Vec<Entry>, String> {
    let mut rows = read_rows(text);
    if let Some(first) = rows.first() {
        let head: Vec<&str> = first.iter().take(2).map(|c| py_strip(c)).collect();
        if head == CSV_HEADER {
            rows.remove(0);
        }
    }
    let entries: Vec<Entry> = rows
        .iter()
        .filter(|row| row.first().is_some_and(|c| !py_strip(c).is_empty()))
        .map(|row| {
            (py_strip(&row[0]).to_owned(), row.get(1).map(|c| py_strip(c).to_owned()).unwrap_or_default())
        })
        .collect();
    if entries.is_empty() {
        return Err("列名と日本語名の行がありません".into());
    }
    Ok(entries)
}

pub fn load_names_csv(path: &Path) -> Result<Vec<Entry>, String> {
    names_from_csv(&read_text(path)?)
}

/// Excel で文字化けしないよう BOM 付き UTF-8 で書く。
pub fn save_names_csv(path: &Path, entries: &[Entry]) -> std::io::Result<()> {
    let mut data = b"\xEF\xBB\xBF".to_vec();
    data.extend_from_slice(names_to_csv(entries).as_bytes());
    std::fs::write(path, data)
}

/// 入れ替えたときの (追加, 変更, 削除) の件数。
pub fn diff_counts(old: &[Entry], new: &[Entry]) -> (usize, usize, usize) {
    let before = ColumnNames::new(old.to_vec());
    let after = ColumnNames::new(new.to_vec());
    let (before, after) = (before.as_map(), after.as_map());
    let added = after.keys().filter(|c| !before.contains_key(*c)).count();
    let changed = after.iter().filter(|(c, j)| before.get(*c).is_some_and(|b| b != *j)).count();
    let removed = before.keys().filter(|c| !after.contains_key(*c)).count();
    (added, changed, removed)
}

#[cfg(test)]
mod tests {
    use super::*;

    const SOURCE: &str = r#"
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
"#;

    fn entries(pairs: &[(&str, &str)]) -> Vec<Entry> {
        pairs.iter().map(|(a, b)| (a.to_string(), b.to_string())).collect()
    }

    fn spec(struct_type: &str, array_name: &str, column_field: usize, japanese_field: usize) -> CSourceSpec {
        CSourceSpec { struct_type: struct_type.into(), array_name: array_name.into(), column_field, japanese_field }
    }

    #[test]
    fn parse_c_source_reads_8th_and_9th_fields() {
        assert_eq!(
            parse_c_source(SOURCE, &CSourceSpec::default()).unwrap(),
            entries(&[("price", "価格"), ("qty", "数量"), ("memo", "メモ \"備考\""), ("price", "重複は最初を使う")])
        );
    }

    #[test]
    fn parse_c_source_with_other_spec() {
        assert_eq!(
            parse_c_source(SOURCE, &spec("OtherInfo", "OutputWrapper2", 8, 9)).unwrap(),
            entries(&[("dummy", "ダミー")])
        );
    }

    #[test]
    fn parse_c_source_errors() {
        let missing = CSourceSpec { array_name: "Missing".into(), ..Default::default() };
        assert!(parse_c_source(SOURCE, &missing).unwrap_err().contains("見つかりません"));
        let fields = CSourceSpec { column_field: 1, japanese_field: 2, ..Default::default() };
        assert!(parse_c_source(SOURCE, &fields).unwrap_err().contains("文字列になっている要素がありません"));
        let zero = CSourceSpec { column_field: 0, ..Default::default() };
        assert!(parse_c_source(SOURCE, &zero).unwrap_err().contains("1 以上"));
    }

    #[test]
    fn load_c_source_shift_jis() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wrapper.c");
        let (bytes, _, _) = encoding_rs::SHIFT_JIS.encode(SOURCE);
        std::fs::write(&path, &bytes).unwrap();
        assert_eq!(load_c_source(&path, &CSourceSpec::default()).unwrap()[0], ("price".into(), "価格".into()));
        assert!(load_c_source(&dir.path().join("none.c"), &CSourceSpec::default()).unwrap_err().contains("開けません"));
    }

    #[test]
    fn lookup_exact_then_case_insensitive_and_first_wins() {
        let names = ColumnNames::new(entries(&[("Price", "価格"), ("price", "小文字"), ("Price", "重複")]));
        assert_eq!(names.lookup("Price"), "価格");
        assert_eq!(names.lookup("price"), "小文字");
        assert_eq!(names.lookup("PRICE"), "価格");
        assert_eq!(names.lookup("none"), "");
        assert!(ColumnNames::default().is_empty());
    }

    #[test]
    fn csv_round_trip() {
        let dir = tempfile::tempdir().unwrap();
        let list = entries(&[("price", "価格"), ("a,b", "カンマ\"と引用符")]);
        let path = dir.path().join("names.csv");
        save_names_csv(&path, &list).unwrap();
        assert!(std::fs::read(&path).unwrap().starts_with(b"\xef\xbb\xbf"));
        assert_eq!(load_names_csv(&path).unwrap(), list);
        assert_eq!(names_from_csv("price,価格\nqty\n,空\n").unwrap(), entries(&[("price", "価格"), ("qty", "")]));
        assert!(names_from_csv("列名,日本語名\n").is_err());
    }

    #[test]
    fn diff() {
        let old = entries(&[("a", "あ"), ("b", "い"), ("c", "う")]);
        let new = entries(&[("a", "あ"), ("b", "変"), ("d", "え")]);
        assert_eq!(diff_counts(&old, &new), (1, 1, 1));
    }
}
