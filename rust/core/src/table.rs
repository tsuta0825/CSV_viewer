//! 1 ファイル分の表。セルの文字列は 1 つの大きな String にまとめて持ち、メモリを小さくする。

/// 列名が空欄の列の名前（「列N」）。
pub fn default_column_name(index: usize) -> String {
    format!("列{}", index + 1)
}

/// ヘッダー行から列名を作る。列名はそのまま（前後の空白も残す）。空欄や足りない分は「列N」。
pub fn clean_header(header: &[String], column_count: usize) -> Vec<String> {
    (0..column_count)
        .map(|i| match header.get(i) {
            Some(name) if !name.trim().is_empty() => name.clone(),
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

    pub fn column_count(&self) -> usize {
        self.columns.len()
    }

    pub fn row_count(&self) -> usize {
        self.row_count
    }

    pub fn cell(&self, row: usize, column: usize) -> &str {
        let index = row * self.columns.len() + column;
        let end = self.ends[index] as usize;
        let start = if index == 0 { 0 } else { self.ends[index - 1] as usize };
        &self.text[start..end]
    }

    /// 列 column の、行ごとの「すぐ上の行と違うか」の印（試作用: 文字列で比べるだけ）。
    pub fn changed_flags(&self, column: usize) -> Vec<u8> {
        let mut flags = vec![0u8; self.row_count];
        for row in 1..self.row_count {
            flags[row] = (self.cell(row, column) != self.cell(row - 1, column)) as u8;
        }
        flags
    }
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
    fn to_tsv_quotes_special_cells() {
        // Python 版 test_to_tsv_quotes_special_cells と同じ例
        let rows = vec![vec!["a", "b"], vec!["c\td", "say \"hi\""], vec!["x\ny", ""]];
        assert_eq!(to_tsv(rows), "a\tb\r\n\"c\td\"\t\"say \"\"hi\"\"\"\r\n\"x\ny\"\t");
    }
}
