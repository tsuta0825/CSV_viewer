//! 試験パターン（xlsm）の取り込み。Python 版の pattern_import.py に当たる。
//!
//! シートの決まった場所から時刻（標準 B12 から下）と列名（標準 D8 から右）を読み、
//! 時刻の行の範囲に値が 1 つ以上ある列の列名と、すべての時刻を取り出す。
//! 時刻は時・分・秒だけで比べる（日付は無視し、メインの CSV の秒より細かいところは切り捨てる）。
//!
//! 特殊な列（設定で列名を決める）は優先列に入れず、その値で時刻の行の色を変える。
//!
//! セルの値の読み方（日付・時刻の型、数値の文字列）は Python 版が使う openpyxl に合わせる。

use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::{Path, PathBuf};

use calamine::{Data, Range, Reader, SheetType, Xlsx};

use crate::table::Grid;
use crate::text::{decimal_value, is_blank, py_float, py_repr_float, py_strip};

pub const PATTERN_SUFFIX: &str = "xlsm";
pub const DEFAULT_TIME_CELL: &str = "B12";
pub const DEFAULT_COLUMN_CELL: &str = "D8";
pub const DEFAULT_PATTERN_COLOR: &str = "#cfe3ff";
pub const SECONDS_PER_DAY: i64 = 24 * 60 * 60;

/// 値で行の色を変える列。colors は (値, 色) の並び（値は value_key でそろえて比べる）。
#[derive(Debug, Clone, PartialEq, Eq, Default, serde::Serialize, serde::Deserialize)]
pub struct SpecialColumn {
    pub column: String,
    pub colors: Vec<(String, String)>,
}

impl SpecialColumn {
    pub fn color_of(&self, key: &str) -> Option<&str> {
        self.colors.iter().find(|(value, _)| value_key_text(value) == key).map(|(_, color)| color.as_str())
    }
}

/// 試験パターンをどこから読むか、どの列の時刻と比べるか、何色で塗るか。
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PatternSettings {
    /// 空欄ならいちばん左のシート
    pub sheet: String,
    /// 時刻の先頭のセル（ここから下へ）
    pub time_cell: String,
    /// 列名の先頭のセル（ここから右へ）
    pub column_cell: String,
    /// メインの CSV の時刻の列名。空欄なら補助 CSV のキー列と同じ列
    pub time_column: String,
    pub color: String,
    /// 特殊な列（上ほど優先）。優先列に入れず、値で時刻の行の色を変える。
    pub special: Vec<SpecialColumn>,
}

impl Default for PatternSettings {
    fn default() -> Self {
        Self {
            sheet: String::new(),
            time_cell: DEFAULT_TIME_CELL.into(),
            column_cell: DEFAULT_COLUMN_CELL.into(),
            time_column: String::new(),
            color: DEFAULT_PATTERN_COLOR.into(),
            special: Vec::new(),
        }
    }
}

/// 1 つの列の、時刻（秒）→ 値（value_key でそろえたもの）。入れた順を覚えておく。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct TimeValues {
    order: Vec<(u32, String)>,
    index: HashMap<u32, usize>,
}

impl TimeValues {
    /// その時刻の値がまだなければ入れる（同じ時刻が 2 回あれば上の行）。
    fn insert_first(&mut self, time: u32, key: String) {
        if !self.index.contains_key(&time) {
            self.index.insert(time, self.order.len());
            self.order.push((time, key));
        }
    }

    pub fn get(&self, time: u32) -> Option<&str> {
        self.index.get(&time).map(|&i| self.order[i].1.as_str())
    }

    /// (時刻, 値) を入れた順（シートの上から）に。
    pub fn iter(&self) -> impl Iterator<Item = (u32, &str)> {
        self.order.iter().map(|(t, v)| (*t, v.as_str()))
    }
}

#[derive(Debug, Clone, Default)]
pub struct ImportedPattern {
    pub path: PathBuf,
    /// 値が 1 つ以上ある列の列名（特殊な列を除く。シートの左からの順）
    pub columns: Vec<String>,
    /// 時刻（0 時からの秒）。シートの上からの順
    pub times: Vec<u32>,
    pub warnings: Vec<String>,
    /// 列名 → 時刻ごとの値。値のあるセルだけ。
    pub values: HashMap<String, TimeValues>,
}

impl ImportedPattern {
    pub fn time_set(&self) -> HashSet<u32> {
        self.times.iter().copied().collect()
    }

    /// 時刻ごとの色。特殊な列（上ほど優先）の値が一覧にあればその色、なければ標準の色。
    pub fn time_colors(&self, settings: &PatternSettings) -> HashMap<u32, String> {
        let mut colors = HashMap::new();
        for &time in &self.times {
            let special = settings.special.iter().find_map(|special| {
                let key = self.values.get(&special.column)?.get(time)?;
                special.color_of(key)
            });
            colors.insert(time, special.unwrap_or(&settings.color).to_owned());
        }
        colors
    }

    /// 特殊な列ごとの値の件数（例: 「特殊な列 mode: ON 5 個・OFF 3 個・一覧にない値 1 個」）。
    pub fn special_summary(&self, settings: &PatternSettings) -> Vec<String> {
        let mut lines = Vec::new();
        for special in &settings.special {
            let Some(found) = self.values.get(&special.column) else {
                lines.push(format!("特殊な列 {}: 試験パターンにありません", special.column));
                continue;
            };
            let mut counts: Vec<(&str, usize)> = Vec::new(); // 初めて出てきた順
            for (_, key) in found.iter() {
                match counts.iter_mut().find(|(k, _)| *k == key) {
                    Some((_, count)) => *count += 1,
                    None => counts.push((key, 1)),
                }
            }
            let mut parts = Vec::new();
            let mut unknown = 0;
            for (key, count) in counts {
                if special.color_of(key).is_none() {
                    unknown += count;
                } else {
                    parts.push(format!("{key} {count} 個"));
                }
            }
            if unknown > 0 {
                parts.push(format!("一覧にない値 {unknown} 個"));
            }
            let body = if parts.is_empty() { "値なし".to_owned() } else { parts.join("・") };
            lines.push(format!("特殊な列 {}: {body}", special.column));
        }
        lines
    }
}

/// "B12" のようなセルの場所を (行, 列)（どちらも 1 始まり）にする。読めなければ None。
pub fn parse_cell(text: &str) -> Option<(u32, u32)> {
    let text = py_strip(text);
    let letters = text.bytes().take_while(u8::is_ascii_alphabetic).count();
    let (column_part, row_part) = text.split_at(letters);
    if !(1..=3).contains(&letters)
        || !(1..=7).contains(&row_part.len())
        || !row_part.bytes().all(|b| b.is_ascii_digit())
        || row_part.starts_with('0')
    {
        return None;
    }
    let column = column_part.bytes().fold(0u32, |n, b| n * 26 + (b.to_ascii_uppercase() - b'A' + 1) as u32);
    if column > 16384 {
        return None; // XFD まで
    }
    Some((row_part.parse().ok()?, column))
}

/// セルの場所がおかしければ理由。
pub fn check_cell(text: &str) -> Option<String> {
    parse_cell(text).is_none().then(|| format!("「{text}」はセルの場所として読めません（例: B12）。"))
}

pub fn cell_name(row: u32, mut column: u32) -> String {
    let mut letters = Vec::new();
    while column > 0 {
        let rest = (column - 1) % 26;
        column = (column - 1) / 26;
        letters.push(b'A' + rest as u8);
    }
    letters.reverse();
    format!("{}{row}", String::from_utf8(letters).expect("ASCII"))
}

/// 文字の中の最初の時刻を 0 時からの秒にする（日付は無視し、秒より細かいところは切り捨てる）。
///
/// Python 版の正規表現 (?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))? と同じ（\d は全角なども含む 10 進の数字）。
pub fn seconds_of_text(text: &str) -> Option<u32> {
    let chars: Vec<char> = text.chars().collect();
    let digit = |i: usize| chars.get(i).and_then(|&c| decimal_value(c));
    let two = |i: usize| Some(digit(i)? * 10 + digit(i + 1)?);
    for start in 0..chars.len() {
        if digit(start).is_none() || (start > 0 && digit(start - 1).is_some()) {
            continue;
        }
        let hours_len = if digit(start + 1).is_some() { 2 } else { 1 };
        let hours = if hours_len == 2 { two(start) } else { digit(start) };
        let colon = start + hours_len;
        if chars.get(colon) != Some(&':') {
            continue;
        }
        let Some(minutes) = two(colon + 1) else { continue };
        let seconds = if chars.get(colon + 3) == Some(&':') { two(colon + 4).unwrap_or(0) } else { 0 };
        let hours = hours?;
        if hours > 23 || minutes > 59 || seconds > 59 {
            return None;
        }
        return Some(hours * 3600 + minutes * 60 + seconds);
    }
    None
}

/// openpyxl が日付・時刻のセルを読んだときの値（Python の型ごと）。
enum PyDate {
    /// datetime.time（0 時からのミリ秒）
    Time(i64),
    /// datetime.datetime（1899-12-30 からの日数, 0 時からのミリ秒）
    DateTime(i64, i64),
    /// datetime.timedelta（マイクロ秒）
    Delta(i128),
}

/// openpyxl の from_excel と同じ変換（1900 年始まりの日付）。
fn from_excel(value: f64, duration: bool) -> PyDate {
    if duration {
        let mut micros = (value * 86_400_000_000.0).round_ties_even() as i128;
        let rest = micros.rem_euclid(1_000_000);
        if rest != 0 {
            // ミリ秒に丸める（round(microseconds, -3)）
            let ms = ((rest as f64) / 1000.0).round_ties_even() as i128 * 1000;
            micros = micros - rest + ms;
        }
        return PyDate::Delta(micros);
    }
    let mut day = value.floor() as i64;
    let mut ms = ((value - value.floor()) * 86_400_000.0).round_ties_even() as i64;
    let rolled = ms >= 86_400_000;
    if rolled {
        day += 1;
        ms -= 86_400_000;
    }
    if (0.0..1.0).contains(&value) && !rolled {
        return PyDate::Time(ms);
    }
    if 0.0 < value && value < 60.0 {
        day += 1;
    }
    PyDate::DateTime(day, ms)
}

fn clock_text(ms: i64) -> String {
    let (seconds, milli) = (ms / 1000, ms % 1000);
    let base = format!("{:02}:{:02}:{:02}", seconds / 3600, seconds / 60 % 60, seconds % 60);
    if milli == 0 {
        base
    } else {
        format!("{base}.{:06}", milli * 1000)
    }
}

/// 1899-12-30 から days 日後の (年, 月, 日)。
fn civil_from_days(days: i64) -> (i64, i64, i64) {
    // 1970-01-01 からの日数にして、Howard Hinnant の方法で年月日にする
    let z = days - 25569 + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + (m <= 2) as i64, m, d)
}

impl PyDate {
    /// Python の str() と同じ文字列。
    fn text(&self) -> String {
        match *self {
            PyDate::Time(ms) => clock_text(ms),
            PyDate::DateTime(day, ms) => {
                let (y, m, d) = civil_from_days(day);
                format!("{y:04}-{m:02}-{d:02} {}", clock_text(ms))
            }
            PyDate::Delta(micros) => {
                let days = micros.div_euclid(86_400_000_000);
                let rest = micros.rem_euclid(86_400_000_000);
                let seconds = rest / 1_000_000;
                let mut text = format!("{}:{:02}:{:02}", seconds / 3600, seconds / 60 % 60, seconds % 60);
                if rest % 1_000_000 != 0 {
                    text += &format!(".{:06}", rest % 1_000_000);
                }
                if days != 0 {
                    text = format!("{days} day{}, {text}", if days.abs() != 1 { "s" } else { "" });
                }
                text
            }
        }
    }

    /// 0 時からの秒（いちばん近い秒に丸める）。
    fn seconds(&self) -> u32 {
        let total = match *self {
            PyDate::Time(ms) | PyDate::DateTime(_, ms) => (ms as f64 / 1000.0).round_ties_even() as i64,
            PyDate::Delta(micros) => (micros as f64 / 1_000_000.0).round_ties_even() as i64,
        };
        total.rem_euclid(SECONDS_PER_DAY) as u32
    }
}

fn py_date(value: &Data) -> Option<PyDate> {
    match value {
        Data::DateTime(date) => Some(from_excel(date.as_f64(), date.is_duration())),
        _ => None,
    }
}

/// Python の str(value)（openpyxl が読んだ値として）。
fn py_str(value: &Data) -> String {
    match value {
        Data::Empty => "None".into(),
        Data::Int(n) => n.to_string(),
        Data::Float(f) => py_repr_float(*f),
        Data::String(s) | Data::DateTimeIso(s) | Data::DurationIso(s) => s.clone(),
        Data::Bool(b) => if *b { "True" } else { "False" }.into(),
        Data::Error(e) => e.to_string(),
        Data::DateTime(_) => py_date(value).expect("日付").text(),
    }
}

/// Excel のセルの時刻を 0 時からの秒にする。
///
/// Excel の時刻は「1 日 = 1」の小数で、読むと 9:01:19.999999 のようにずれることがあるので、
/// いちばん近い秒に丸める（Excel 側は h:mm:ss で書いてある前提）。
pub fn seconds_of_cell(value: &Data) -> Option<u32> {
    let fraction_seconds = |n: f64| ((n.rem_euclid(1.0) * 86400.0).round_ties_even() as i64).rem_euclid(SECONDS_PER_DAY) as u32;
    match value {
        Data::Empty | Data::Bool(_) => None,
        Data::DateTime(_) => py_date(value).map(|d| d.seconds()),
        Data::Int(n) => Some(fraction_seconds(*n as f64)),
        Data::Float(f) => Some(fraction_seconds(*f)),
        Data::String(s) | Data::DateTimeIso(s) | Data::DurationIso(s) => seconds_of_text(s),
        Data::Error(e) => seconds_of_text(&e.to_string()),
    }
}

/// 数値の値をそろえる（整数なら 1、そうでなければ repr）。
fn number_key(number: f64) -> String {
    if number.fract() == 0.0 {
        if number == 0.0 {
            "0".into()
        } else {
            format!("{number:.0}") // 大きな数も Python の str(int(x)) と同じく全部の桁
        }
    } else {
        py_repr_float(number)
    }
}

/// 設定に書いた値や文字のセルの値をそろえる。前後の空白を無視し、数値なら 1 と 1.0 を同じにする。
pub fn value_key_text(value: &str) -> String {
    let text = py_strip(value);
    match py_float(text) {
        Some(number) if !text.contains('_') && number.is_finite() => number_key(number),
        _ => text.to_owned(),
    }
}

/// 特殊な列のセルの値をそろえる。
pub fn value_key(value: &Data) -> String {
    match value {
        Data::Empty => String::new(),
        Data::Bool(b) => if *b { "TRUE" } else { "FALSE" }.into(),
        Data::Int(n) => number_key(*n as f64),
        Data::Float(f) => number_key(*f),
        other => value_key_text(&py_str(other)),
    }
}

pub fn time_text(seconds: u32) -> String {
    format!("{}:{:02}:{:02}", seconds / 3600, seconds % 3600 / 60, seconds % 60)
}

fn blank(value: Option<&Data>) -> bool {
    match value {
        None | Some(Data::Empty) => true,
        Some(Data::String(s)) => is_blank(s),
        _ => false,
    }
}

/// 列名のセルの値を文字にする（数値の列名なら 12.0 ではなく 12）。
fn name_of(value: &Data) -> String {
    match value {
        Data::Float(f) if f.fract() == 0.0 && f.is_finite() => number_key(*f),
        other => py_str(other),
    }
}

fn file_name(path: &Path) -> String {
    path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

/// xlsm から列名と時刻を読む。読めなければ理由（そのまま画面に出す）。
pub fn load_pattern(path: &Path, settings: &PatternSettings) -> Result<ImportedPattern, String> {
    let name = file_name(path);
    let suffix = path.extension().and_then(|e| e.to_str()).map(str::to_ascii_lowercase);
    if suffix.as_deref() != Some(PATTERN_SUFFIX) {
        return Err(format!("{name} は xlsm ではありません。"));
    }
    let (Some(time_at), Some(column_at)) = (parse_cell(&settings.time_cell), parse_cell(&settings.column_cell)) else {
        return Err(check_cell(&settings.time_cell).or_else(|| check_cell(&settings.column_cell)).unwrap_or_default());
    };
    // 数式のセルは、Excel が最後に保存したときの計算結果を読む。
    let mut book: Xlsx<_> =
        calamine::open_workbook(path).map_err(|error| format!("{name} を開けませんでした: {error}"))?;
    let sheet_name = if settings.sheet.is_empty() {
        let first = book.sheets_metadata().iter().find(|s| s.typ == SheetType::WorkSheet).map(|s| s.name.clone());
        first.ok_or_else(|| format!("{name} を開けませんでした: シートがありません"))?
    } else {
        let names = book.sheet_names();
        if !names.contains(&settings.sheet) {
            return Err(format!("{name} にシート「{}」がありません（あるシート: {}）。", settings.sheet, names.join("、")));
        }
        settings.sheet.clone()
    };
    let sheet = book.worksheet_range(&sheet_name).map_err(|error| format!("{name} を開けませんでした: {error}"))?;
    let special: HashSet<&str> = settings.special.iter().map(|s| s.column.as_str()).collect();
    read_sheet(path, &sheet, time_at, column_at, &special)
}

fn read_sheet(
    path: &Path,
    sheet: &Range<Data>,
    (time_row, time_column): (u32, u32),
    (name_row, name_column): (u32, u32),
    special: &HashSet<&str>,
) -> Result<ImportedPattern, String> {
    let at = |row: u32, column: u32| sheet.get_value((row - 1, column - 1));
    let name = file_name(path);
    let mut warnings = Vec::new();

    // 時刻: 先頭のセルから下へ、最初の空欄の手前まで。
    let mut times = Vec::new();
    let mut time_rows = Vec::new();
    let mut row = time_row;
    while let Some(value) = at(row, time_column).filter(|v| !blank(Some(v))) {
        match seconds_of_cell(value) {
            Some(seconds) => {
                times.push(seconds);
                time_rows.push(row);
            }
            None => warnings.push(format!(
                "{} の「{}」は時刻として読めないので飛ばしました。",
                cell_name(row, time_column),
                py_str(value)
            )),
        }
        row += 1;
    }

    // 列名: 先頭のセルから右へ、最初の空欄の手前まで。
    let mut names = Vec::new();
    let mut column = name_column;
    while let Some(value) = at(name_row, column).filter(|v| !blank(Some(v))) {
        names.push(name_of(value));
        column += 1;
    }

    if names.is_empty() {
        return Err(format!("{name} の {} から右に列名がありません。", cell_name(name_row, name_column)));
    }
    if time_rows.is_empty() {
        return Err(format!("{name} の {} から下に時刻がありません。", cell_name(time_row, time_column)));
    }

    // 時刻の行の範囲に値が 1 つ以上ある列だけ取り出す（特殊な列は優先列に入れない）。
    // 値は時刻ごとに覚える（特殊な列の色に使う）。
    let mut values: HashMap<String, TimeValues> = HashMap::new();
    for (&row, &time) in time_rows.iter().zip(&times) {
        for (offset, column_name) in names.iter().enumerate() {
            let value = at(row, name_column + offset as u32);
            if let Some(value) = value.filter(|v| !blank(Some(v))) {
                values.entry(column_name.clone()).or_default().insert_first(time, value_key(value));
            }
        }
    }
    let columns =
        names.iter().filter(|n| values.contains_key(*n) && !special.contains(n.as_str())).cloned().collect();
    Ok(ImportedPattern { path: path.to_owned(), columns, times, warnings, values })
}

/// 時刻の列の値（の時・分・秒）が times のどれかに当てはまる行（元の行番号）→ その時刻（秒）。
pub fn pattern_rows<G: Grid + ?Sized>(data: &G, time_column: Option<usize>, times: &HashSet<u32>) -> BTreeMap<usize, u32> {
    let Some(column) = time_column.filter(|&c| !times.is_empty() && c < data.column_count()) else {
        return BTreeMap::new();
    };
    (0..data.row_count())
        .filter_map(|row| seconds_of_text(data.cell(row, column)).filter(|s| times.contains(s)).map(|s| (row, s)))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::table::Table;

    #[test]
    fn cells_and_times() {
        assert_eq!(parse_cell("b12"), Some((12, 2)));
        assert_eq!(parse_cell("AA1"), Some((1, 27)));
        assert_eq!(parse_cell(" XFD1048576 "), Some((1048576, 16384)));
        assert_eq!(parse_cell("12B"), None);
        assert_eq!(parse_cell("A0"), None);
        assert_eq!(parse_cell("XFE1"), None);
        assert_eq!(parse_cell("ＡA1"), None);
        assert_eq!(cell_name(12, 2), "B12");
        assert_eq!(cell_name(1, 27), "AA1");
        assert_eq!(seconds_of_text("2026-12-01 09:01:20.987"), Some(9 * 3600 + 60 + 20)); // 切り捨て
        assert_eq!(seconds_of_text("9:01"), Some(9 * 3600 + 60));
        assert_eq!(seconds_of_text("abc"), None);
        assert_eq!(seconds_of_text("25:00:00"), None);
        assert_eq!(seconds_of_text("123:45 9:00"), Some(9 * 3600));
        assert_eq!(seconds_of_text("１２:３４"), Some(12 * 3600 + 34 * 60));
        assert_eq!(seconds_of_text("9:01:5"), Some(9 * 3600 + 60));
        // Excel の小数の時刻のずれは丸める
        let time = |v: f64| Data::DateTime(calamine::ExcelDateTime::new(v, calamine::ExcelDateTimeType::DateTime, false));
        assert_eq!(seconds_of_cell(&time((9.0 * 3600.0 + 79.999999) / 86400.0)), Some(9 * 3600 + 80));
        assert_eq!(seconds_of_cell(&Data::Float((9.0 * 3600.0 + 80.0) / 86400.0 - 1e-9)), Some(9 * 3600 + 80));
        assert_eq!(seconds_of_cell(&Data::Float(45000.25)), Some(6 * 3600)); // 日付つきの数値は時刻の部分だけ
        assert_eq!(seconds_of_cell(&Data::Bool(true)), None);
        assert_eq!(py_str(&time(46357.999988426)), "2026-12-01 23:59:59");
        assert_eq!(py_str(&time(0.5)), "12:00:00");
    }

    #[test]
    fn value_key_normalizes() {
        assert_eq!(value_key_text(" ON "), "ON");
        for one in [value_key(&Data::Int(1)), value_key(&Data::Float(1.0)), value_key_text("1.0"), value_key_text(" 1 ")] {
            assert_eq!(one, "1");
        }
        assert_eq!(value_key(&Data::Float(0.5)), "0.5");
        assert_eq!(value_key_text("0.50"), "0.5");
        assert_eq!(value_key_text("1_0"), "1_0");
        assert_eq!(value_key_text("nan"), "nan");
        assert_eq!(value_key(&Data::Empty), "");
        assert_eq!(value_key(&Data::Bool(false)), "FALSE");
        assert_eq!(value_key_text("1e20"), "100000000000000000000");
        assert_eq!(value_key_text("-0.0"), "0");
    }

    #[test]
    fn pattern_rows_match_by_second() {
        let raw = [
            vec!["date", "v"],
            vec!["2026-12-01 09:01:19.999", "a"],
            vec!["2026-12-01 09:01:20.000", "b"],
            vec!["2026-12-02 09:01:20.987", "c"],
            vec!["09:01:21", "d"],
            vec!["", "e"],
        ];
        let data = Table::from_rows(&raw, 2);
        let times = HashSet::from([9 * 3600 + 80]);
        assert_eq!(pattern_rows(&data, Some(0), &times), BTreeMap::from([(1, 9 * 3600 + 80), (2, 9 * 3600 + 80)]));
        assert!(pattern_rows(&data, None, &times).is_empty());
    }
}
