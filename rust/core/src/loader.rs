//! フォルダ内の OC_数字.csv（ファイル名の形は設定で変えられる）の検出と、CSV ファイルの読み込み。
//! Python 版の loader.py に当たる。

use std::collections::HashMap;
use std::path::{Path, PathBuf};

use crate::pycsv::{self, Sink};
use crate::table::{clean_header, Table, TableBuilder};
use crate::text::decimal_digits_value;

/// 読み込むファイル名の形。# が番号の部分。
pub const DEFAULT_FILE_PATTERN: &str = "OC_#.csv";
const NUMBER_MARK: char = '#';
const BAD_FILE_CHARS: &str = "\\/:*?\"<>|";
pub const DELIMITERS: [u8; 3] = [b',', b'\t', b';'];
const SNIFF_CHARS: usize = 64 * 1024;
const SNIFF_LINES: usize = 50;

/// 区切り文字の画面での呼び方。
pub fn delimiter_name(delimiter: u8) -> String {
    match delimiter {
        b',' => "カンマ".into(),
        b'\t' => "タブ".into(),
        b';' => "セミコロン".into(),
        other => char::from(other).to_string(),
    }
}

/// ファイル名の形がおかしければ、その理由を返す（正しければ None）。
pub fn check_file_pattern(pattern: &str) -> Option<String> {
    let pattern = crate::text::py_strip(pattern);
    if pattern.is_empty() {
        return Some("ファイル名の形が空です".into());
    }
    if pattern.matches(NUMBER_MARK).count() != 1 {
        return Some("番号の部分を # で 1 つだけ書いてください（例: OC_#.csv）".into());
    }
    if pattern.chars().any(|ch| BAD_FILE_CHARS.contains(ch)) {
        let chars: Vec<String> = BAD_FILE_CHARS.chars().map(String::from).collect();
        return Some(format!("ファイル名に使えない文字（{}）が入っています", chars.join(" ")));
    }
    None
}

/// 画面に出す呼び方。'OC_#.csv' → 'OC_数字.csv'。
pub fn describe_file_pattern(pattern: &str) -> String {
    crate::text::py_strip(pattern).replace(NUMBER_MARK, "数字")
}

/// ファイル名の形。前と後ろの文字（大文字小文字は区別しない）の間に数字が 1 つ以上。
#[derive(Debug, Clone)]
pub struct FilePattern {
    before: Vec<char>,
    after: Vec<char>,
}

fn fold(ch: char) -> char {
    ch.to_lowercase().next().unwrap_or(ch)
}

impl FilePattern {
    pub fn new(pattern: &str) -> Result<Self, String> {
        if let Some(problem) = check_file_pattern(pattern) {
            return Err(problem);
        }
        let (before, after) = crate::text::py_strip(pattern).split_once(NUMBER_MARK).unwrap();
        Ok(Self { before: before.chars().map(fold).collect(), after: after.chars().map(fold).collect() })
    }

    /// 当てはまれば番号。
    pub fn number(&self, name: &str) -> Option<u128> {
        let chars: Vec<char> = name.chars().collect();
        let (b, a) = (self.before.len(), self.after.len());
        if chars.len() < b + a + 1 {
            return None;
        }
        let head = chars[..b].iter().map(|&c| fold(c));
        let tail = chars[chars.len() - a..].iter().map(|&c| fold(c));
        if !head.eq(self.before.iter().copied()) || !tail.eq(self.after.iter().copied()) {
            return None;
        }
        decimal_digits_value(&chars[b..chars.len() - a])
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CsvFileEntry {
    pub number: u128,
    pub path: PathBuf,
}

/// folder 直下の、pattern（# が番号）に当てはまるファイルを番号の数値順で返す。
///
/// サブフォルダは見ない。OC_1.csv と OC_01.csv のように同じ番号が複数あるときは、名前の短い方を使う。
pub fn discover_files(folder: &Path, pattern: &str) -> Vec<CsvFileEntry> {
    let Ok(pattern) = FilePattern::new(pattern) else { return vec![] };
    let Ok(read) = std::fs::read_dir(folder) else { return vec![] };
    let mut children: Vec<(String, PathBuf)> = read
        .filter_map(Result::ok)
        .filter_map(|e| e.file_name().into_string().ok().map(|name| (name, e.path())))
        .collect();
    children.sort_by(|(a, _), (b, _)| a.chars().count().cmp(&b.chars().count()).then_with(|| a.cmp(b)));
    let mut found: HashMap<u128, PathBuf> = HashMap::new();
    for (name, path) in children {
        if let Some(number) = pattern.number(&name) {
            if path.is_file() {
                found.entry(number).or_insert(path);
            }
        }
    }
    let mut entries: Vec<CsvFileEntry> =
        found.into_iter().map(|(number, path)| CsvFileEntry { number, path }).collect();
    entries.sort_by_key(|e| e.number);
    entries
}

#[derive(Debug, Default)]
pub struct LoadResult {
    pub table: Table,
    pub encoding: String,
    pub delimiter: u8,
    pub warnings: Vec<String>,
}

/// バイト列を文字列にする。戻り値は (文字列, 文字コード名, 警告)。
pub fn decode_bytes(data: &[u8]) -> (String, &'static str, Vec<String>) {
    const BOM_UTF8: &[u8] = b"\xEF\xBB\xBF";
    if let Some(rest) = data.strip_prefix(BOM_UTF8) {
        if let Ok(text) = std::str::from_utf8(rest) {
            return (text.to_owned(), "UTF-8 (BOM付き)", vec![]);
        }
        let text = String::from_utf8_lossy(rest).into_owned();
        return (text, "UTF-8 (BOM付き)", vec![undecodable("UTF-8 (BOM付き)")]);
    }
    if data.starts_with(b"\xFF\xFE") || data.starts_with(b"\xFE\xFF") {
        let encoding = if data[0] == 0xFF { encoding_rs::UTF_16LE } else { encoding_rs::UTF_16BE };
        let (text, had_errors) = encoding.decode_with_bom_removal(data);
        let warnings = if had_errors { vec![undecodable("UTF-16")] } else { vec![] };
        return (text.into_owned(), "UTF-16", warnings);
    }
    if let Ok(text) = std::str::from_utf8(data) {
        return (text.to_owned(), "UTF-8", vec![]);
    }
    let (text, had_errors) = crate::cp932::decode(data);
    let warnings = if had_errors { vec![undecodable("Shift_JIS")] } else { vec![] };
    (text, "Shift_JIS", warnings)
}

fn undecodable(label: &str) -> String {
    format!("文字コードを判定できませんでした。{label} として読み、読めない文字は「�」で表示しています。")
}

/// 行ごとの列数だけを数える（区切り文字の判定用）。
struct CountSink {
    counts: Vec<usize>,
}

impl Sink for CountSink {
    fn field_bytes(&mut self, _bytes: &[u8]) {}
    fn save_field(&mut self) {}
    fn end_record(&mut self, field_count: usize) -> bool {
        if field_count > 0 {
            self.counts.push(field_count);
        }
        self.counts.len() < SNIFF_LINES
    }
}

/// 最も多い値と、その回数（同じ回数なら先に出た方）。Python の Counter.most_common(1)。
fn most_common(values: &[usize]) -> Option<(usize, usize)> {
    let mut tally: HashMap<usize, usize> = HashMap::new();
    let mut order = Vec::new();
    for &value in values {
        let count = tally.entry(value).or_insert(0);
        if *count == 0 {
            order.push(value);
        }
        *count += 1;
    }
    let top = order.iter().map(|v| tally[v]).max()?;
    order.into_iter().find(|v| tally[v] == top).map(|v| (v, top))
}

/// 先頭の数十行を見て、列数が最もそろう区切り文字を選ぶ。判定できなければカンマ。
pub fn detect_delimiter(text: &str) -> u8 {
    let mut sample = text;
    if let Some((cut, _)) = text.char_indices().nth(SNIFF_CHARS) {
        sample = &text[..cut];
        if let Some(newline) = sample.rfind('\n') {
            if newline > 0 {
                sample = &sample[..newline];
            }
        }
    }
    let mut best = b',';
    let mut best_score = (0.0f64, 0usize);
    for delimiter in DELIMITERS {
        let mut sink = CountSink { counts: Vec::new() };
        pycsv::parse(sample, delimiter, &mut sink);
        let Some((mode, mode_count)) = most_common(&sink.counts) else { continue };
        if mode < 2 {
            continue;
        }
        let score = (mode_count as f64 / sink.counts.len() as f64, mode);
        if score > best_score {
            best = delimiter;
            best_score = score;
        }
    }
    best
}

/// CSV を読み込む。読めなければ空の表と警告。
pub fn load_csv(path: &Path) -> LoadResult {
    let data = match std::fs::read(path) {
        Ok(data) => data,
        Err(error) => {
            return LoadResult {
                table: Table::default(),
                encoding: "-".into(),
                delimiter: b',',
                warnings: vec![format!("ファイルを読み込めませんでした: {error}")],
            }
        }
    };
    let (text, encoding, mut warnings) = decode_bytes(&data);
    drop(data);
    let delimiter = detect_delimiter(&text);
    let (table, parse_warnings) = parse_text(&text, delimiter);
    warnings.extend(parse_warnings);
    LoadResult { table, encoding: encoding.into(), delimiter, warnings }
}

/// 全部のフィールドを 1 つのバイト列にためる。最初の空でない行はヘッダーとして別に取っておく。
struct TableSink {
    cells: Vec<u8>,
    ends: Vec<u32>,
    lengths: Vec<u32>,
    header: Option<Vec<String>>,
}

impl Sink for TableSink {
    fn field_bytes(&mut self, bytes: &[u8]) {
        self.cells.extend_from_slice(bytes);
    }
    fn save_field(&mut self) {
        self.ends.push(self.cells.len() as u32);
    }
    fn end_record(&mut self, field_count: usize) -> bool {
        if field_count == 0 {
            return true; // 空行は飛ばす
        }
        if self.header.is_none() {
            let mut header = Vec::with_capacity(field_count);
            let mut start = 0;
            for &end in &self.ends {
                header.push(String::from_utf8_lossy(&self.cells[start..end as usize]).into_owned());
                start = end as usize;
            }
            self.header = Some(header);
            self.cells.clear();
            self.ends.clear();
            return true;
        }
        self.lengths.push(field_count as u32);
        true
    }
}

/// CSV の文字列を表にする。1 行目はヘッダー。列数が足りない行は空欄で埋める。戻り値は (表, 警告)。
pub fn parse_text(text: &str, delimiter: u8) -> (Table, Vec<String>) {
    let mut warnings = Vec::new();
    let mut sink = TableSink {
        cells: Vec::with_capacity(text.len()),
        ends: Vec::new(),
        lengths: Vec::new(),
        header: None,
    };
    pycsv::parse(text, delimiter, &mut sink);
    let TableSink { cells, ends, lengths, header } = sink;
    // 区切り文字と引用符だけを取り除いたので、正しい UTF-8 のまま。
    let cells = String::from_utf8(cells).expect("UTF-8 の文字の途中で切れない");
    let has_header = header.is_some();
    let header = header.unwrap_or_default();
    let column_count = lengths.iter().map(|&n| n as usize).chain([header.len()]).max().unwrap_or(0);

    let mut all_lengths: Vec<usize> = Vec::with_capacity(lengths.len() + 1);
    if has_header {
        all_lengths.push(header.len());
    }
    all_lengths.extend(lengths.iter().map(|&n| n as usize));
    if let Some((usual, _)) = most_common(&all_lengths) {
        let ragged = all_lengths.iter().filter(|&&n| n != usual).count();
        if ragged > 0 {
            warnings.push(format!(
                "列数がほかの行と違う行が {} 行あります。足りない列は空欄で表示しています。",
                format_count(ragged)
            ));
        }
    }

    let columns = clean_header(&header, column_count);
    if lengths.iter().all(|&n| n as usize == column_count) {
        return (Table::from_parts(columns, lengths.len(), cells, ends), warnings);
    }
    let mut builder = TableBuilder::new(column_count, lengths.len(), cells.len());
    let mut start = 0usize;
    let mut cell_index = 0usize;
    let mut fields: Vec<&str> = Vec::with_capacity(column_count);
    for &length in &lengths {
        fields.clear();
        for _ in 0..length {
            let end = ends[cell_index] as usize;
            fields.push(&cells[start..end]);
            start = end;
            cell_index += 1;
        }
        builder.push_row(fields.iter().copied());
    }
    (builder.finish(columns), warnings)
}

/// 1234567 → "1,234,567"
pub fn format_count(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (i, ch) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(ch);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn touch(path: &Path, text: &str) {
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, text).unwrap();
    }

    fn rows(result: &LoadResult) -> Vec<Vec<String>> {
        let t = &result.table;
        let mut out = vec![t.columns.clone()];
        for r in 0..t.row_count() {
            out.push((0..t.column_count()).map(|c| t.cell(r, c).to_owned()).collect());
        }
        out
    }

    #[test]
    fn discover_files_numeric_order_and_ignores_others() {
        let dir = tempfile::tempdir().unwrap();
        for name in ["OC_10.csv", "OC_2.csv", "OC_1.csv", "other.csv", "OC_a.csv", "OC_3.txt", "XOC_4.csv"] {
            touch(&dir.path().join(name), "a,b\n1,2\n");
        }
        touch(&dir.path().join("sub").join("OC_5.csv"), "a\n");
        std::fs::create_dir(dir.path().join("OC_6.csv")).unwrap();
        let numbers: Vec<u128> =
            discover_files(dir.path(), DEFAULT_FILE_PATTERN).iter().map(|e| e.number).collect();
        assert_eq!(numbers, [1, 2, 10]);
    }

    #[test]
    fn discover_files_zero_padding_counts_as_same_number() {
        let dir = tempfile::tempdir().unwrap();
        for name in ["OC_01.csv", "OC_1.csv", "oc_2.CSV"] {
            touch(&dir.path().join(name), "a\n");
        }
        let found: Vec<(u128, String)> = discover_files(dir.path(), DEFAULT_FILE_PATTERN)
            .into_iter()
            .map(|e| (e.number, e.path.file_name().unwrap().to_string_lossy().into_owned()))
            .collect();
        assert_eq!(found, [(1, "OC_1.csv".to_string()), (2, "oc_2.CSV".to_string())]);
    }

    #[test]
    fn discover_files_missing_folder() {
        let dir = tempfile::tempdir().unwrap();
        assert!(discover_files(&dir.path().join("nothing"), DEFAULT_FILE_PATTERN).is_empty());
    }

    #[test]
    fn decode_utf8_bom_sjis_and_fallback() {
        let (text, label, _) = decode_bytes("\u{feff}名前".as_bytes());
        assert_eq!((text.as_str(), label), ("名前", "UTF-8 (BOM付き)"));
        let (text, label, _) = decode_bytes("名前".as_bytes());
        assert_eq!((text.as_str(), label), ("名前", "UTF-8"));
        let (sjis, _, _) = encoding_rs::SHIFT_JIS.encode("名前");
        let (text, label, _) = decode_bytes(&sjis);
        assert_eq!((text.as_str(), label), ("名前", "Shift_JIS"));
        let (text, _, warnings) = decode_bytes(b"\x81\xff\xff");
        assert!(text.contains('�') && !warnings.is_empty());
    }

    #[test]
    fn detects_delimiter() {
        assert_eq!(detect_delimiter("a,b,c\n1,2,3\n"), b',');
        assert_eq!(detect_delimiter("a\tb\tc\n1\t2,5\t3\n"), b'\t');
        assert_eq!(detect_delimiter("a;b\n1;2\n"), b';');
        assert_eq!(detect_delimiter("only\none\n"), b',');
    }

    #[test]
    fn load_csv_pads_ragged_rows_and_warns() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("OC_1.csv");
        touch(&path, "a,b,c\n1,2,3\n4,5\n\n6,7,8,9\n");
        let result = load_csv(&path);
        assert_eq!(result.table.column_count(), 4);
        assert_eq!(
            rows(&result),
            [["a", "b", "c", "列4"], ["1", "2", "3", ""], ["4", "5", "", ""], ["6", "7", "8", "9"]]
        );
        assert_eq!(result.warnings.len(), 1);
    }

    #[test]
    fn load_csv_quoted_newlines_and_sjis() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("OC_1.csv");
        let (bytes, _, _) = encoding_rs::SHIFT_JIS.encode("名前,メモ\r\n山田,\"1行目\r\n2行目\"\r\n");
        std::fs::write(&path, &bytes).unwrap();
        let result = load_csv(&path);
        assert_eq!(result.encoding, "Shift_JIS");
        assert_eq!(rows(&result), [["名前", "メモ"], ["山田", "1行目\r\n2行目"]]);
        assert!(result.warnings.is_empty());
    }

    #[test]
    fn load_csv_unreadable() {
        let dir = tempfile::tempdir().unwrap();
        let result = load_csv(&dir.path().join("OC_9.csv"));
        assert_eq!(result.table.row_count(), 0);
        assert!(!result.warnings.is_empty());
    }

    #[test]
    fn file_pattern_check_and_discovery() {
        assert_eq!(check_file_pattern("OC_#.csv"), None);
        assert_eq!(check_file_pattern("OC_#_result.csv"), None);
        assert!(check_file_pattern("OC.csv").unwrap().contains("1 つだけ"));
        assert!(check_file_pattern("#_#.csv").unwrap().contains("1 つだけ"));
        assert!(check_file_pattern("sub/OC_#.csv").unwrap().contains("使えない文字"));
        assert!(check_file_pattern("  ").unwrap().contains('空'));
        assert_eq!(describe_file_pattern("LOG_#.txt"), "LOG_数字.txt");

        let dir = tempfile::tempdir().unwrap();
        for name in ["LOG_2.txt", "log_10.TXT", "LOG_x.txt", "OC_1.csv", "LOG_3_old.txt", "LOG_1.txt"] {
            touch(&dir.path().join(name), "a\n");
        }
        let found: Vec<(u128, String)> = discover_files(dir.path(), "LOG_#.txt")
            .into_iter()
            .map(|e| (e.number, e.path.file_name().unwrap().to_string_lossy().into_owned()))
            .collect();
        assert_eq!(
            found,
            [(1, "LOG_1.txt".into()), (2, "LOG_2.txt".into()), (10, "log_10.TXT".to_string())]
        );
        let old: Vec<u128> = discover_files(dir.path(), "LOG_#_old.txt").iter().map(|e| e.number).collect();
        assert_eq!(old, [3]);
        let default: Vec<u128> =
            discover_files(dir.path(), DEFAULT_FILE_PATTERN).iter().map(|e| e.number).collect();
        assert_eq!(default, [1]);
    }
}
