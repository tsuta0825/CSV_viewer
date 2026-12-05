//! 1 ファイル分の表と、列の探し方・列の並び・変化の計算。Python 版の table_data.py に当たる。
//!
//! セルの文字列は 1 つの大きな String にまとめて持ち、メモリを小さくする。

use std::collections::HashSet;

use crate::text::{is_blank, is_py_digit_str, same_value, to_number};

/// 最初の何列を固定列にするか。
pub const FIXED_COLUMN_COUNT: usize = 3;

/// 列名が空欄の列の名前（「列N」）。
pub fn default_column_name(index: usize) -> String {
    format!("列{}", index + 1)
}

/// ヘッダー行から列名を作る。列名はそのまま（前後の空白も残す）。空欄や足りない分は「列N」。
pub fn clean_header(header: &[String], column_count: usize) -> Vec<String> {
    (0..column_count)
        .map(|i| match header.get(i) {
            Some(name) if !is_blank(name) => name.clone(),
            _ => default_column_name(i),
        })
        .collect()
}

/// 表のデータ。1 行目（ヘッダー）は列名として別に持ち、`row_count` には含めない。
#[derive(Debug, Default)]
pub struct Table {
    pub columns: Vec<String>,
    row_count: usize,
    /// 全セルの文字列をつなげたもの。
    text: String,
    /// セルごとの終わりの位置（行×列の順）。始まりは 1 つ前のセルの終わり。
    ends: Vec<u32>,
}

impl Table {
    /// 列数がそろった行のセル（ends は行×列の順のセルの終わり）から作る。
    pub fn from_parts(columns: Vec<String>, row_count: usize, mut text: String, mut ends: Vec<u32>) -> Self {
        debug_assert_eq!(ends.len(), row_count * columns.len());
        text.shrink_to_fit();
        ends.shrink_to_fit();
        Self { columns, row_count, text, ends }
    }

    /// 行のリスト（1 行目はヘッダー）から作る。Python 版の TableData(raw_rows, column_count) と同じ。
    /// 列が足りない行は空欄で埋め、多い分は捨てる。
    pub fn from_rows<S: AsRef<str>>(raw_rows: &[Vec<S>], column_count: usize) -> Self {
        let header: Vec<String> =
            raw_rows.first().map(|h| h.iter().map(|c| c.as_ref().to_owned()).collect()).unwrap_or_default();
        let body = raw_rows.get(1..).unwrap_or(&[]);
        let mut builder = TableBuilder::new(column_count, body.len(), 0);
        for row in body {
            builder.push_row(row.iter().map(AsRef::as_ref));
        }
        builder.finish(clean_header(&header, column_count))
    }


    pub fn column_count(&self) -> usize {
        self.columns.len()
    }

    pub fn row_count(&self) -> usize {
        self.row_count
    }

    /// 列 column のセルを上から順に（行の位置の計算を省いて直接引く）。
    pub fn column_cells(&self, column: usize) -> impl Iterator<Item = &str> + '_ {
        let width = self.columns.len();
        (0..self.row_count).map(move |row| {
            let index = row * width + column;
            let start = if index == 0 { 0 } else { self.ends[index - 1] as usize };
            &self.text[start..self.ends[index] as usize]
        })
    }

    pub fn cell(&self, row: usize, column: usize) -> &str {
        let index = row * self.columns.len() + column;
        let end = self.ends[index] as usize;
        let start = if index == 0 { 0 } else { self.ends[index - 1] as usize };
        &self.text[start..end]
    }
}

/// 行と列でセルを引ける表（1 ファイルの Table と、全部つなげた CombinedTable）。
/// 変化の計算などはこの上に書いてあるので、どちらの表でも同じ結果になる。
pub trait Grid {
    fn columns(&self) -> &[String];
    fn row_count(&self) -> usize;
    fn cell(&self, row: usize, column: usize) -> &str;

    fn column_count(&self) -> usize {
        self.columns().len()
    }

    /// 列名 name の列番号（find_column と同じ決まり）。
    fn column_index(&self, name: &str) -> Option<usize> {
        find_column(self.columns(), name)
    }

    /// 空欄以外の値がすべて数値として読める列なら true（空欄だけの列は false）。
    fn is_numeric(&self, column: usize) -> bool {
        numeric_scan((0..self.row_count()).map(|row| self.cell(row, column))) == Some(true)
    }

    /// 列 column の、行ごとの「すぐ上の行から値が変わったか」の印（1 なら変わった。先頭の行は 0）。
    /// 比べ方は same_value（'1,000' と '1000' は同じ）。
    fn changed_flags(&self, column: usize) -> Vec<u8> {
        change_flags_of((0..self.row_count()).map(|row| self.cell(row, column)))
    }

    /// 2 行目以降のうち、上の行から値が変わった行の割合（0〜1）。
    fn change_rate(&self, column: usize) -> f64 {
        if self.row_count() < 2 {
            return 0.0;
        }
        let changed = self.changed_flags(column).iter().filter(|&&f| f != 0).count();
        changed as f64 / (self.row_count() - 1) as f64
    }

    /// 表示する行（元の行番号）をファイルの順のまま。change_columns を渡すと、その列のどれかが
    /// 上の行から変わった行（と先頭の行）だけにする。
    fn row_order(&self, change_columns: Option<&[usize]>) -> Vec<usize> {
        let Some(columns) = change_columns else { return (0..self.row_count()).collect() };
        let flags: Vec<Vec<u8>> = columns.iter().map(|&c| self.changed_flags(c)).collect();
        let mask = changed_rows(self.row_count(), flags.iter().map(Vec::as_slice));
        (0..self.row_count()).filter(|&r| mask[r]).collect()
    }

    /// 変化を比べる列（元の列番号）。固定列と、除外リストの列名の列は比べない。
    fn compared_columns<'a>(&self, excluded: impl IntoIterator<Item = &'a str>) -> Vec<usize>
    where
        Self: Sized,
    {
        let excluded = find_columns(self.columns(), excluded);
        (FIXED_COLUMN_COUNT.min(self.column_count())..self.column_count())
            .filter(|c| !excluded.contains(c))
            .collect()
    }
}

/// 上の行の値 above から here に変わったか（same_value で同じなら変わっていない）。
pub fn values_differ(above: &str, here: &str) -> bool {
    above != here && !same_value(here, above)
}

/// 上から順のセルについて、行ごとに values_differ(上のセル, そのセル) の印（先頭の行は 0）。
/// 結果は values_differ を 1 行ずつ呼ぶのと同じ。数値として読んだ結果は次の行でも使い、
/// 1 つのセルを 2 回読まない（same_value の近道も同じ順に使う）。
pub fn change_flags_of<'a>(cells: impl Iterator<Item = &'a str>) -> Vec<u8> {
    let mut flags = Vec::with_capacity(cells.size_hint().0);
    let mut above: Option<&str> = None;
    let mut above_number: Option<Option<f64>> = None; // 上のセルを読んだ結果（まだ読んでいなければ None）
    for here in cells {
        let mut here_number = None;
        let differ = match above {
            None => false, // 先頭の行
            Some(above) if above == here => false,
            Some(above) if is_py_digit_str(here) && is_py_digit_str(above) && !here.starts_with('0') && !above.starts_with('0') => true,
            Some(above) => {
                let number = to_number(here);
                here_number = Some(number);
                match number {
                    None => true,
                    Some(number) => *above_number.get_or_insert_with(|| to_number(above)) != Some(number),
                }
            }
        };
        flags.push(differ as u8);
        above = Some(here);
        above_number = here_number;
    }
    flags
}

impl Grid for Table {
    fn columns(&self) -> &[String] {
        &self.columns
    }

    fn row_count(&self) -> usize {
        self.row_count
    }

    fn cell(&self, row: usize, column: usize) -> &str {
        Table::cell(self, row, column)
    }

    /// 既定のものと同じ結果。セルの位置を直接引く（行の位置の計算を省く）。
    fn changed_flags(&self, column: usize) -> Vec<u8> {
        change_flags_of(self.column_cells(column))
    }

    fn is_numeric(&self, column: usize) -> bool {
        numeric_scan(self.column_cells(column)) == Some(true)
    }
}

/// 列のセルを上から見て、空欄以外がすべて数値として読めれば Some(空欄以外があったか)、
/// 読めない値があれば None。一度見た値は読み直さない。
pub fn numeric_scan<'a>(cells: impl Iterator<Item = &'a str>) -> Option<bool> {
    let mut seen: HashSet<&str> = HashSet::new();
    let mut any_value = false;
    for cell in cells {
        if !seen.insert(cell) || is_blank(cell) {
            continue;
        }
        any_value = true;
        to_number(cell)?;
    }
    Some(any_value)
}

/// 列ごとの変化の印から、どれかの列が上の行から変わった行なら true の印にする。先頭の行はいつも true。
pub fn changed_rows<'a>(row_count: usize, flags: impl IntoIterator<Item = &'a [u8]>) -> Vec<bool> {
    let mut mask = vec![false; row_count];
    for column in flags {
        for (hit, &flag) in mask.iter_mut().zip(column) {
            *hit |= flag != 0;
        }
    }
    if let Some(first) = mask.first_mut() {
        *first = true;
    }
    mask
}

/// 列名 name の列番号。すべての機能で同じ決まりで探す。
///
/// 完全一致だけ（大文字小文字・前後の空白が違えば別の列）。同じ名前の列が 2 つ以上なら左の列。
pub fn find_column(columns: &[String], name: &str) -> Option<usize> {
    columns.iter().position(|c| c == name)
}

/// names のそれぞれを find_column で探した列番号の集まり（見つからない名前は無視）。
pub fn find_columns<'a>(columns: &[String], names: impl IntoIterator<Item = &'a str>) -> HashSet<usize> {
    names.into_iter().filter_map(|name| find_column(columns, name)).collect()
}

/// 画面に出す列名。前後に空白があれば見えるように引用符で囲む。
pub fn show_column_name(name: &str) -> String {
    if name != crate::text::py_strip(name) {
        format!("\"{name}\"")
    } else {
        name.to_owned()
    }
}

/// まったく同じ名前の列が 2 つ以上あれば警告の文。
pub fn duplicate_name_warning(columns: &[String]) -> Option<String> {
    let mut seen: HashSet<&str> = HashSet::new();
    let mut same: Vec<&str> = Vec::new();
    for name in columns {
        if !seen.insert(name) && !same.contains(&name.as_str()) {
            same.push(name);
        }
    }
    if same.is_empty() {
        return None;
    }
    let names: Vec<String> = same.iter().map(|n| show_column_name(n)).collect();
    Some(format!("同じ名前の列があります（左の列を使います）: {}", names.join("、")))
}

/// 表示する列の並び（元の列番号）。
///
/// 並びは [最初の 3 列（固定）] [優先列（priority の順）] [残りの列（元の順）]。
/// only_priority なら残りの列は並べない。priority に固定列の名前や存在しない名前があっても無視する。
pub fn compute_column_order(columns: &[String], priority: &[String], only_priority: bool) -> Vec<usize> {
    let fixed: Vec<usize> = (0..FIXED_COLUMN_COUNT.min(columns.len())).collect();
    let mut used: HashSet<usize> = fixed.iter().copied().collect();
    let mut order = fixed;
    for name in priority {
        if let Some(index) = find_column(columns, name) {
            if used.insert(index) {
                order.push(index);
            }
        }
    }
    if !only_priority {
        order.extend((0..columns.len()).filter(|i| !used.contains(i)));
    }
    order
}

/// 行を 1 行ずつ足して表を作る。
pub struct TableBuilder {
    column_count: usize,
    row_count: usize,
    text: String,
    ends: Vec<u32>,
}

impl TableBuilder {
    pub fn new(column_count: usize, rows_hint: usize, bytes_hint: usize) -> Self {
        Self {
            column_count,
            row_count: 0,
            text: String::with_capacity(bytes_hint),
            ends: Vec::with_capacity(rows_hint * column_count),
        }
    }

    /// 1 行足す。列が足りない分は空欄、多い分は捨てる（column_count は最大の列数にしておく）。
    pub fn push_row<'a>(&mut self, cells: impl IntoIterator<Item = &'a str>) {
        let mut pushed = 0;
        for cell in cells.into_iter().take(self.column_count) {
            self.text.push_str(cell);
            self.ends.push(self.text.len() as u32);
            pushed += 1;
        }
        let end = self.text.len() as u32;
        for _ in pushed..self.column_count {
            self.ends.push(end);
        }
        self.row_count += 1;
    }

    pub fn finish(mut self, columns: Vec<String>) -> Table {
        self.text.shrink_to_fit();
        self.ends.shrink_to_fit();
        Table { columns, row_count: self.row_count, text: self.text, ends: self.ends }
    }
}

fn quote_tsv(cell: &str, out: &mut String) {
    if cell.contains(['\t', '\n', '\r', '"']) {
        out.push('"');
        out.push_str(&cell.replace('"', "\"\""));
        out.push('"');
    } else {
        out.push_str(cell);
    }
}

/// Excel にそのまま貼り付けられるタブ区切りの文字列にする（Python 版の to_tsv と同じ決まり）。
pub fn to_tsv<'a, R, C>(rows: R) -> String
where
    R: IntoIterator<Item = C>,
    C: IntoIterator<Item = &'a str>,
{
    let mut out = String::new();
    for (i, row) in rows.into_iter().enumerate() {
        if i > 0 {
            out.push_str("\r\n");
        }
        for (j, cell) in row.into_iter().enumerate() {
            if j > 0 {
                out.push('\t');
            }
            quote_tsv(cell, &mut out);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn change_flags_match_values_differ_row_by_row() {
        // 数値・桁区切り・0 始まり・全角・文字・空欄を混ぜた並びを、いろいろな順で比べる
        let values = ["1", "1.0", "1,000", "1000", "01", "001", "２", "2", "", " ", "x", "1e3", "-0", "0", "inf", "1,0,0,0"];
        for start in 0..values.len() {
            for step in 1..values.len() {
                let cells: Vec<&str> = (0..40).map(|i| values[(start + i * step) % values.len()]).collect();
                let expected: Vec<u8> =
                    (0..cells.len()).map(|r| (r > 0 && values_differ(cells[r - 1], cells[r])) as u8).collect();
                assert_eq!(change_flags_of(cells.iter().copied()), expected, "{cells:?}");
            }
        }
        assert!(change_flags_of(std::iter::empty()).is_empty());
    }

    #[test]
    fn to_tsv_quotes_special_cells() {
        // Python 版 test_to_tsv_quotes_special_cells と同じ例
        let rows = vec![vec!["a", "b"], vec!["c\td", "say \"hi\""], vec!["x\ny", ""]];
        assert_eq!(to_tsv(rows), "a\tb\r\n\"c\td\"\t\"say \"\"hi\"\"\"\r\n\"x\ny\"\t");
    }
}
