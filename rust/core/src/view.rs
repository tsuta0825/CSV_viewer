//! 表示上の行・列を元のデータに対応づける。Python 版の CsvTableModel のうち、画面に関係しない部分。
//!
//! 表示上の列の並びは [固定列] [優先列] [残りの列]（compute_column_order）。
//! 行の色はルールで決める（手でつけた色・試験パターンの色はあとで足す）。

use std::ops::Range;
use std::sync::OnceLock;

use crate::coloring::{evaluate_rules, text_color_for, ColorRule};
use crate::column_names::ColumnNames;
use crate::table::{compute_column_order, show_column_name, to_tsv, Grid, FIXED_COLUMN_COUNT};

/// 1 つの表を、画面に出す順で見る。
pub struct TableView<G: Grid> {
    pub data: G,
    /// 表示上の列 → 元の列番号
    columns: Vec<usize>,
    /// 表示上の行 → 元の行番号
    rows: Vec<usize>,
    /// 元の行ごとの、当てはまったルールの色
    rule_colors: Vec<Option<String>>,
    /// 元の列ごとの「数値の列か」（右寄せに使う。見たときに調べる）
    numeric: Vec<OnceLock<bool>>,
}

impl<G: Grid> TableView<G> {
    pub fn new(data: G, priority: &[String], rules: &[ColorRule]) -> Self {
        let columns = compute_column_order(data.columns(), priority, false);
        let rows = (0..data.row_count()).collect();
        let rule_colors = evaluate_rules(&data, rules)
            .into_iter()
            .map(|found| found.map(|index| rules[index].color.clone()))
            .collect();
        let numeric = (0..data.column_count()).map(|_| OnceLock::new()).collect();
        Self { data, columns, rows, rule_colors, numeric }
    }

    pub fn row_count(&self) -> usize {
        self.rows.len()
    }

    pub fn column_count(&self) -> usize {
        self.columns.len()
    }

    /// 左に固定する列の数。
    pub fn fixed_column_count(&self) -> usize {
        FIXED_COLUMN_COUNT.min(self.columns.len())
    }

    pub fn source_column(&self, view_column: usize) -> usize {
        self.columns[view_column]
    }

    pub fn source_row(&self, view_row: usize) -> usize {
        self.rows[view_row]
    }

    pub fn column_name(&self, view_column: usize) -> &str {
        &self.data.columns()[self.columns[view_column]]
    }

    /// 列見出しの 2 段（上：日本語名、下：画面に出す列名）。Python 版の header_text。
    pub fn header(&self, view_column: usize, names: &ColumnNames) -> (String, String) {
        let name = self.column_name(view_column);
        (names.lookup(name).to_owned(), show_column_name(name))
    }

    pub fn cell_text(&self, view_row: usize, view_column: usize) -> &str {
        self.data.cell(self.rows[view_row], self.columns[view_column])
    }

    /// 数値の列なら true（右寄せにする）。
    pub fn is_numeric(&self, view_column: usize) -> bool {
        let column = self.columns[view_column];
        *self.numeric[column].get_or_init(|| self.data.is_numeric(column))
    }

    /// 行の背景色（なければ None）。
    pub fn row_color(&self, view_row: usize) -> Option<&str> {
        self.rule_colors[self.rows[view_row]].as_deref()
    }

    /// 行の背景色の上の文字色。
    pub fn row_text_color(&self, view_row: usize) -> Option<&'static str> {
        self.row_color(view_row).map(text_color_for)
    }

    /// 行番号の欄の文字（ファイルでの行番号）。
    pub fn row_label(&self, view_row: usize) -> String {
        (self.rows[view_row] + 1).to_string()
    }

    /// 表示上の範囲を、表の外にはみ出さないように切る。
    pub fn clamp(&self, rows: Range<usize>, columns: Range<usize>) -> (Range<usize>, Range<usize>) {
        let row_end = rows.end.min(self.row_count());
        let column_end = columns.end.min(self.column_count());
        (rows.start.min(row_end)..row_end, columns.start.min(column_end)..column_end)
    }

    /// 範囲のセルを、Excel に貼れるタブ区切りにする。
    pub fn tsv(&self, rows: Range<usize>, columns: Range<usize>) -> String {
        let (rows, columns) = self.clamp(rows, columns);
        to_tsv(rows.map(|r| columns.clone().map(move |c| self.cell_text(r, c))))
    }

    /// 列幅を決めるための、先頭の行の中でいちばん幅を取りそうな文字列（1 行目だけ）。
    /// 画面で実際の幅を測る。全角の文字は 2 文字分と数える。
    pub fn widest_sample(&self, view_column: usize, sample_rows: usize) -> &str {
        let mut widest = "";
        let mut widest_width = 0;
        for row in 0..self.row_count().min(sample_rows) {
            let line = self.cell_text(row, view_column).split('\n').next().unwrap_or("");
            let width: usize = line.chars().map(|ch| if (ch as u32) < 0x1100 { 1 } else { 2 }).sum();
            if width > widest_width {
                widest = line;
                widest_width = width;
            }
        }
        widest
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::coloring::Condition;
    use crate::table::Table;

    fn table() -> Table {
        let rows = vec![
            vec!["no", "c1", "c2", "num", " sp ", "text"],
            vec!["1", "a", "x", "10", " p ", "long text"],
            vec!["2", "b", "y", "1,000", "q", "日本語の長い文"],
            vec!["3", "c", "z", "", "r", "s"],
        ];
        Table::from_rows(&rows, 6)
    }

    #[test]
    fn column_order_follows_priority() {
        let view = TableView::new(table(), &["text".into(), "c1".into(), "missing".into()], &[]);
        let names: Vec<&str> = (0..view.column_count()).map(|c| view.column_name(c)).collect();
        assert_eq!(names, ["no", "c1", "c2", "text", "num", " sp "]);
        assert_eq!(view.fixed_column_count(), 3);
        assert_eq!(view.cell_text(1, 3), "日本語の長い文");
        assert_eq!(view.source_column(3), 5);
    }

    #[test]
    fn header_numeric_and_labels() {
        let view = TableView::new(table(), &[], &[]);
        let names = ColumnNames::new(vec![("NUM".into(), "数".into())]);
        assert_eq!(view.header(3, &names), ("数".to_owned(), "num".to_owned()));
        assert_eq!(view.header(4, &names), (String::new(), "\" sp \"".to_owned()));
        assert!(view.is_numeric(0));
        assert!(view.is_numeric(3));
        assert!(!view.is_numeric(1));
        assert_eq!(view.row_label(2), "3");
    }

    #[test]
    fn rule_colors_and_text_color() {
        let rules = vec![
            ColorRule {
                name: String::new(),
                color: "#202020".into(),
                conditions: vec![Condition::new("c1", "equals", "b", "")],
                enabled: true,
            },
            ColorRule {
                name: String::new(),
                color: "#ffd54f".into(),
                conditions: vec![Condition::new("no", "ge", "2", "")],
                enabled: true,
            },
        ];
        let view = TableView::new(table(), &[], &rules);
        assert_eq!(view.row_color(0), None);
        assert_eq!(view.row_color(1), Some("#202020"));
        assert_eq!(view.row_text_color(1), Some("#ffffff"));
        assert_eq!(view.row_color(2), Some("#ffd54f"));
        assert_eq!(view.row_text_color(2), Some("#000000"));
    }

    #[test]
    fn tsv_and_clamp() {
        let view = TableView::new(table(), &["text".into()], &[]);
        assert_eq!(view.tsv(0..2, 2..4), "x\tlong text\r\ny\t日本語の長い文");
        assert_eq!(view.tsv(2..10, 5..10), "r");
        assert_eq!(view.clamp(5..9, 1..2), (3..3, 1..2));
    }

    #[test]
    fn widest_sample_counts_wide_chars() {
        let view = TableView::new(table(), &[], &[]);
        assert_eq!(view.widest_sample(5, 50), "日本語の長い文");
        assert_eq!(view.widest_sample(5, 1), "long text");
        assert_eq!(view.widest_sample(3, 50), "1,000");
    }
}
