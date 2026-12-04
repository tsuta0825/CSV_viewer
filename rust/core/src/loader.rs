//! CSV ファイルの読み込み（文字コードと区切り文字の判定、解析）。Python 版の loader.py に当たる。

use std::collections::HashMap;
use std::path::Path;

use crate::table::{clean_header, Table, TableBuilder};

pub const DELIMITERS: [u8; 3] = [b',', b'\t', b';'];
const SNIFF_CHARS: usize = 64 * 1024;
const SNIFF_LINES: usize = 50;

#[derive(Debug)]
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
        let (text, _) = encoding_rs::UTF_8.decode_without_bom_handling(rest);
        return (text.into_owned(), "UTF-8 (BOM付き)", vec![undecodable("UTF-8 (BOM付き)")]);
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
    let (text, had_errors) = encoding_rs::SHIFT_JIS.decode_without_bom_handling(data);
    let warnings = if had_errors { vec![undecodable("Shift_JIS")] } else { vec![] };
    (text.into_owned(), "Shift_JIS", warnings)
}

fn undecodable(label: &str) -> String {
    format!("文字コードを判定できませんでした。{label} として読み、読めない文字は「�」で表示しています。")
}

fn reader(text: &str, delimiter: u8) -> csv::Reader<&[u8]> {
    csv::ReaderBuilder::new()
        .has_headers(false)
        .flexible(true)
        .delimiter(delimiter)
        .from_reader(text.as_bytes())
}

/// 先頭の数十行を見て、列数が最もそろう区切り文字を選ぶ。判定できなければカンマ。
pub fn detect_delimiter(text: &str) -> u8 {
    let mut sample = text;
    if text.chars().nth(SNIFF_CHARS).is_some() {
        let cut = text.char_indices().nth(SNIFF_CHARS).map(|(i, _)| i).unwrap_or(text.len());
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
        let mut counts: Vec<usize> = Vec::new();
        let mut record = csv::ByteRecord::new();
        let mut rdr = reader(sample, delimiter);
        while counts.len() < SNIFF_LINES {
            match rdr.read_byte_record(&mut record) {
                Ok(true) => counts.push(record.len()),
                _ => break,
            }
        }
        if counts.is_empty() {
            continue;
        }
        // 最も多い列数（同じ回数なら先に出た方）
        let mut tally: HashMap<usize, usize> = HashMap::new();
        let mut order: Vec<usize> = Vec::new();
        for &count in &counts {
            let entry = tally.entry(count).or_insert(0);
            if *entry == 0 {
                order.push(count);
            }
            *entry += 1;
        }
        let top = order.iter().map(|c| tally[c]).max().unwrap();
        let mode = order.iter().copied().find(|c| tally[c] == top).unwrap();
        if mode < 2 {
            continue;
        }
        let score = (tally[&mode] as f64 / counts.len() as f64, mode);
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

/// CSV の文字列を表にする。1 行目はヘッダー。列数が足りない行は空欄で埋める。
pub fn parse_text(text: &str, delimiter: u8) -> (Table, Vec<String>) {
    let mut warnings = Vec::new();
    let mut rdr = reader(text, delimiter);
    let mut record = csv::StringRecord::new();
    let mut header: Option<Vec<String>> = None;
    // まず全部を読み、行ごとの列数を覚える（列数がそろっていれば、そのまま表にする）。
    let mut cells = String::with_capacity(text.len());
    let mut ends: Vec<u32> = Vec::new();
    let mut lengths: Vec<u32> = Vec::new();
    let mut parsed_rows = 0usize;
    loop {
        match rdr.read_record(&mut record) {
            Ok(true) => {
                parsed_rows += 1;
                if header.is_none() {
                    header = Some(record.iter().map(str::to_owned).collect());
                    continue;
                }
                for field in record.iter() {
                    cells.push_str(field);
                    ends.push(cells.len() as u32);
                }
                lengths.push(record.len() as u32);
            }
            Ok(false) => break,
            Err(error) => {
                warnings.push(format!(
                    "CSV の解析中にエラーが出たため、{} 行目以降は表示していません（{error}）。",
                    parsed_rows + 1
                ));
                break;
            }
        }
    }
    let header = header.unwrap_or_default();
    let column_count = lengths.iter().map(|&n| n as usize).chain([header.len()]).max().unwrap_or(0);

    let mut all_lengths: Vec<usize> = Vec::with_capacity(lengths.len() + 1);
    if parsed_rows > 0 {
        all_lengths.push(header.len());
    }
    all_lengths.extend(lengths.iter().map(|&n| n as usize));
    let ragged = most_common_mismatch(&all_lengths);
    if ragged > 0 {
        warnings.push(format!(
            "列数がほかの行と違う行が {} 行あります。足りない列は空欄で表示しています。",
            format_count(ragged)
        ));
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

/// 最も多い列数と違う行の数。
fn most_common_mismatch(lengths: &[usize]) -> usize {
    if lengths.is_empty() {
        return 0;
    }
    let mut tally: HashMap<usize, usize> = HashMap::new();
    let mut order = Vec::new();
    for &n in lengths {
        let entry = tally.entry(n).or_insert(0);
        if *entry == 0 {
            order.push(n);
        }
        *entry += 1;
    }
    let top = order.iter().map(|n| tally[n]).max().unwrap();
    let usual = order.into_iter().find(|n| tally[n] == top).unwrap();
    lengths.iter().filter(|&&n| n != usual).count()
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
