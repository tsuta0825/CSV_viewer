//! 表示上の行・列を元のデータに対応づける。Python 版の CsvTableModel のうち、画面に関係しない部分。
//!
//! 表示上の行・列は、元の番号のリスト（rows・columns）で元のデータに対応づける。
//! 補助 CSV を差し込んでいるときは、補助の行・列を負の番号（補助の j 番目は !j）で表す。

use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::{Arc, OnceLock};

use crate::aux_csv::{AuxTable, AuxView};
use crate::coloring::{evaluate_rules, text_color_for, ColorRule};
use crate::column_names::ColumnNames;
use crate::combined::CombinedTable;
use crate::loader::LoadResult;
use crate::table::{changed_rows, compute_column_order, show_column_name, to_tsv, Grid, FIXED_COLUMN_COUNT};
use crate::text::casefold;

/// セルの文字がこれ以上長い（か改行を含む）ときは、ツールチップに全部を出す。
const TOOLTIP_MIN_LENGTH: usize = 40;

/// 表のデータ。1 ファイルか、全部つなげた表。
#[derive(Clone)]
pub enum Data {
    Single(Arc<LoadResult>),
    Combined(Arc<CombinedTable>),
}

impl Data {
    pub fn combined(&self) -> Option<&CombinedTable> {
        match self {
            Data::Combined(table) => Some(table),
            Data::Single(_) => None,
        }
    }

    /// つなげた表で、行 row のファイルに列 column がなければ true。
    fn missing_in_file(&self, row: usize, column: usize) -> bool {
        self.combined().is_some_and(|t| t.is_absent(row, column))
    }
}

impl Grid for Data {
    fn columns(&self) -> &[String] {
        match self {
            Data::Single(r) => &r.table.columns,
            Data::Combined(t) => &t.columns,
        }
    }

    fn row_count(&self) -> usize {
        match self {
            Data::Single(r) => r.table.row_count(),
            Data::Combined(t) => t.row_count(),
        }
    }

    fn cell(&self, row: usize, column: usize) -> &str {
        match self {
            Data::Single(r) => r.table.cell(row, column),
            Data::Combined(t) => t.cell(row, column),
        }
    }

    fn changed_flags(&self, column: usize) -> Vec<u8> {
        match self {
            Data::Single(r) => r.table.changed_flags(column),
            Data::Combined(t) => t.changed_flags(column),
        }
    }

    fn is_numeric(&self, column: usize) -> bool {
        match self {
            Data::Single(r) => r.table.is_numeric(column),
            Data::Combined(t) => t.is_numeric(column),
        }
    }
}

/// items のそれぞれに work を、CPU の数までの糸で手分けして呼ぶ（空なら何もしない）。
fn in_parallel(items: &[usize], work: impl Fn(usize) + Sync) {
    if items.is_empty() {
        return;
    }
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get()).min(items.len());
    let next = std::sync::atomic::AtomicUsize::new(0);
    std::thread::scope(|scope| {
        for _ in 0..threads {
            scope.spawn(|| loop {
                let i = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                let Some(&item) = items.get(i) else { break };
                work(item);
            });
        }
    });
}

/// 差し込む補助 CSV（problem があれば差し込まない）。
#[derive(Clone)]
pub struct ActiveAux {
    pub table: Arc<AuxTable>,
    pub view: AuxView,
}

/// 除外する列名（変化フィルタ・強調）。None ならオフ。
pub type Excluded = Option<BTreeSet<String>>;

/// 色の絞り込み。残す色（小文字の "#rrggbb"。"" は色のない行）。None ならオフ。
pub type ColorFilter = Option<BTreeSet<String>>;

/// 色の絞り込みの一覧の 1 行（今の表にある色と、その行数）。
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ColorCount {
    /// 小文字の "#rrggbb"。"" は色のない行
    pub color: String,
    /// 色の付き方（色のルールの名前・「手動」・「試験パターン」を「・」でつなげたもの。色なしは「色なし」）
    pub label: String,
    /// 色以外の絞り込み（変化した行だけ）のあとの、その色の行の数
    pub count: usize,
    /// 今残している色か
    pub checked: bool,
}

/// 色の比べ方（大文字小文字を区別しない）。
pub fn color_key(color: &str) -> String {
    color.trim().to_ascii_lowercase()
}

/// 範囲（表示上の行・列。両端を含む）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CellRange {
    pub top: usize,
    pub bottom: usize,
    pub left: usize,
    pub right: usize,
}

/// 1 つの表を、画面に出す順で見る。
pub struct TableView {
    data: Data,
    names: Arc<ColumnNames>,
    priority: Vec<String>,
    /// 固定列と優先列だけを表示する
    pub only_priority: bool,
    /// 列名フィルタ。列名・日本語名にこの文字を含む列（と固定列）だけを表示する
    pub filter_text: String,
    /// 変化フィルタ（上の行から変わった行だけ）
    pub change_excluded: Excluded,
    /// 変化したセルの強調（行は減らさない）
    pub highlight_excluded: Excluded,
    /// 色の絞り込み（残す色）
    color_filter: ColorFilter,
    /// 色以外の絞り込みのあとの行（元の行番号。補助の行は含まない）
    base_rows: Vec<usize>,
    /// base_rows の色ごとの行数
    color_counts: Vec<ColorCount>,
    aux: Option<ActiveAux>,
    columns: Vec<isize>,
    rows: Vec<isize>,
    /// 比べている元の列番号（目立たせる列）
    change_columns: HashSet<usize>,
    /// 行ごとに当たった色のルール（rules の番号）
    rule_hits: Vec<Option<usize>>,
    /// 色のルールの（名前, 色）
    rules: Vec<(String, String)>,
    /// 手でつけた色（元の行番号 → 色）。ルールの色・試験パターンの色より優先
    manual_colors: HashMap<usize, String>,
    /// 中身が変わるたびに増やす（画面はこれが変わったら覚えたセルを捨てる）
    version: u64,
    /// 試験パターンの時刻の行（元の行番号 → 色）
    pattern_rows: HashMap<usize, String>,
    flags: Vec<OnceLock<Vec<u8>>>,
    numeric: Vec<OnceLock<bool>>,
}

impl TableView {
    pub fn new(data: Data, names: Arc<ColumnNames>, priority: &[String], only_priority: bool, rules: &[ColorRule]) -> Self {
        let column_count = data.column_count();
        let mut view = Self {
            names,
            priority: priority.to_vec(),
            only_priority,
            filter_text: String::new(),
            change_excluded: None,
            highlight_excluded: None,
            color_filter: None,
            base_rows: vec![],
            color_counts: vec![],
            aux: None,
            columns: vec![],
            rows: vec![],
            change_columns: HashSet::new(),
            rule_hits: vec![],
            rules: vec![],
            manual_colors: HashMap::new(),
            pattern_rows: HashMap::new(),
            flags: (0..column_count).map(|_| OnceLock::new()).collect(),
            numeric: (0..column_count).map(|_| OnceLock::new()).collect(),
            version: 0,
            data,
        };
        view.set_rules(rules);
        view.columns = view.compute_columns();
        view.select_rows();
        view
    }

    pub fn data(&self) -> &Data {
        &self.data
    }

    pub fn aux(&self) -> Option<&ActiveAux> {
        self.aux.as_ref()
    }

    pub fn priority(&self) -> &[String] {
        &self.priority
    }

    fn active_aux(&self) -> Option<&ActiveAux> {
        self.aux.as_ref().filter(|a| a.view.problem.is_empty())
    }

    // ---- 状態の変更 ----

    /// 列名フィルタ・変化フィルタ・変化したセルの強調を決めて、列と行を選び直す。
    pub fn set_view(&mut self, filter_text: &str, change_excluded: Excluded, highlight_excluded: Excluded) {
        self.version += 1;
        self.filter_text = filter_text.to_owned();
        self.change_excluded = change_excluded;
        self.highlight_excluded = highlight_excluded;
        self.columns = self.compute_columns();
        self.select_rows();
    }

    /// 補助 CSV の差し込みを変える（None でオフ）。
    pub fn set_aux(&mut self, aux: Option<ActiveAux>) {
        self.version += 1;
        self.aux = aux;
        self.columns = self.compute_columns();
        self.select_rows();
    }

    /// 優先列と「優先列だけ表示」を変える。変わったら true。
    pub fn set_priority(&mut self, priority: &[String], only_priority: bool) -> bool {
        self.version += 1;
        self.priority = priority.to_vec();
        let old_only = self.only_priority;
        self.only_priority = only_priority;
        let order = self.compute_columns();
        if order == self.columns && only_priority == old_only {
            return false;
        }
        self.columns = order;
        if self.compares_changes() {
            self.select_rows(); // 表示している列だけを比べるときは、比べる列も変わる
        }
        true
    }

    pub fn set_rules(&mut self, rules: &[ColorRule]) {
        self.version += 1;
        self.rule_hits = evaluate_rules(&self.data, rules);
        self.rules = rules.iter().map(|r| (r.name.clone(), r.color.clone())).collect();
        self.apply_colors();
    }

    pub fn color_filter(&self) -> &ColorFilter {
        &self.color_filter
    }

    /// 色の絞り込みを変える（None でオフ）。
    pub fn set_color_filter(&mut self, filter: ColorFilter) {
        let filter = filter.map(|colors| colors.iter().map(|c| if c.is_empty() { String::new() } else { color_key(c) }).collect());
        if filter == self.color_filter {
            return;
        }
        self.version += 1;
        self.color_filter = filter;
        self.apply_colors();
    }

    /// 色以外の絞り込みのあとの、色ごとの行数（出てきた順。色のない行は最後。残している色で今はない色も 0 行で出す）。
    pub fn color_counts(&self) -> &[ColorCount] {
        &self.color_counts
    }

    pub fn set_names(&mut self, names: Arc<ColumnNames>) {
        self.version += 1;
        self.names = names;
        if !self.filter_text.is_empty() {
            self.columns = self.compute_columns(); // 日本語名でも絞り込むので、列を選び直す
            self.select_rows();
        }
    }

    pub fn set_pattern(&mut self, rows: HashMap<usize, String>) {
        self.version += 1;
        self.pattern_rows = rows;
        self.apply_colors();
    }

    pub fn manual_colors(&self) -> &HashMap<usize, String> {
        &self.manual_colors
    }

    pub fn set_manual_colors(&mut self, colors: HashMap<usize, String>) {
        self.version += 1;
        self.manual_colors = colors;
        self.apply_colors();
    }

    /// 中身が変わるたびに増える番号。
    pub fn version(&self) -> u64 {
        self.version
    }

    pub fn pattern_rows(&self) -> &HashMap<usize, String> {
        &self.pattern_rows
    }

    /// 変化フィルタか変化したセルの強調がオン（上の行と比べている）なら true。
    pub fn compares_changes(&self) -> bool {
        self.change_excluded.is_some() || self.highlight_excluded.is_some()
    }

    fn compute_columns(&self) -> Vec<isize> {
        let mut order: Vec<isize> = compute_column_order(self.data.columns(), &self.priority, self.only_priority)
            .into_iter()
            .map(|c| c as isize)
            .collect();
        let fixed = FIXED_COLUMN_COUNT.min(order.len());
        if let Some(aux) = self.active_aux() {
            let rest = order.split_off(fixed);
            order.extend(aux.view.shown.iter().map(|&j| !(j as isize)));
            order.extend(rest);
        }
        if !self.filter_text.is_empty() {
            let needle = casefold(&self.filter_text);
            let rest = order.split_off(fixed);
            order.extend(rest.into_iter().filter(|&c| self.name_matches(c, &needle)));
        }
        order
    }

    fn source_name(&self, column: isize) -> &str {
        if column < 0 {
            self.aux.as_ref().map_or("", |a| a.table.columns[!column as usize].as_str())
        } else {
            &self.data.columns()[column as usize]
        }
    }

    fn name_matches(&self, column: isize, needle: &str) -> bool {
        let name = self.source_name(column);
        casefold(name).contains(needle) || casefold(self.names.lookup(name)).contains(needle)
    }

    /// 列ごとの変化の印（はじめて使うときに計算して覚える）。足りない列はまとめて並列に計算する。
    fn ensure_flags(&self, columns: &[usize]) {
        let missing: Vec<usize> = columns.iter().copied().filter(|&c| self.flags[c].get().is_none()).collect();
        in_parallel(&missing, |column| {
            let _ = self.flags[column].set(self.data.changed_flags(column));
        });
    }

    /// 表示上の列 view_columns の「数値の列か」を、まだなら並列に調べて覚える（タイルを作る前に呼ぶ）。
    pub fn ensure_numeric(&self, view_columns: std::ops::Range<usize>) {
        let missing: Vec<usize> = view_columns
            .filter_map(|c| usize::try_from(*self.columns.get(c)?).ok())
            .filter(|&c| self.numeric[c].get().is_none())
            .collect();
        in_parallel(&missing, |column| {
            let _ = self.numeric[column].set(self.data.is_numeric(column));
        });
    }

    fn column_flags(&self, column: usize) -> &[u8] {
        self.flags[column].get_or_init(|| self.data.changed_flags(column))
    }

    /// 上の行から値が変わった行の割合（除外リストの画面で使う）。
    pub fn change_rate(&self, column: usize) -> f64 {
        let rows = self.data.row_count();
        if rows < 2 {
            return 0.0;
        }
        let changed = self.column_flags(column).iter().filter(|&&f| f != 0).count();
        changed as f64 / (rows - 1) as f64
    }

    /// すべての列の変化の割合（並列に計算する）。
    pub fn change_rates(&self) -> Vec<f64> {
        let all: Vec<usize> = (0..self.data.column_count()).collect();
        self.ensure_flags(&all);
        all.into_iter().map(|c| self.change_rate(c)).collect()
    }

    fn select_rows(&mut self) {
        let excluded = self.change_excluded.as_ref().or(self.highlight_excluded.as_ref());
        let columns = match excluded {
            None => {
                self.change_columns.clear();
                None
            }
            Some(excluded) => {
                let mut columns = self.data.compared_columns(excluded.iter().map(String::as_str));
                if self.only_priority || !self.filter_text.is_empty() {
                    // 表示している列だけを比べる
                    let shown: HashSet<isize> = self.columns.iter().copied().collect();
                    columns.retain(|&c| shown.contains(&(c as isize)));
                }
                self.change_columns = columns.iter().copied().collect();
                Some(columns)
            }
        };
        // 行を減らすのは変化フィルタだけ。強調だけなら全部の行を残す。
        let main_rows: Vec<usize> = match (&columns, &self.change_excluded) {
            (Some(columns), Some(_)) => {
                self.ensure_flags(columns);
                let mask = changed_rows(self.data.row_count(), columns.iter().map(|&c| self.column_flags(c)));
                (0..self.data.row_count()).filter(|&r| mask[r]).collect()
            }
            _ => (0..self.data.row_count()).collect(),
        };
        if let Some(columns) = &columns {
            self.ensure_flags(columns); // 強調で目立たせる印も先に計算しておく
        }
        self.base_rows = main_rows;
        self.apply_colors();
    }

    /// 色ごとの行数を数え直し、色の絞り込みをかけて表示する行を決める（色が変わったときにも呼ぶ）。
    fn apply_colors(&mut self) {
        let mut counts: Vec<ColorCount> = Vec::new();
        let mut index: HashMap<String, usize> = HashMap::new();
        let mut kept: Vec<usize> = Vec::with_capacity(self.base_rows.len());
        for &row in &self.base_rows {
            let (key, source) = match self.source_color(row) {
                Some((color, source)) => (color_key(color), source),
                None => (String::new(), "色なし"),
            };
            let i = *index.entry(key.clone()).or_insert_with(|| {
                counts.push(ColorCount { color: key.clone(), label: String::new(), count: 0, checked: false });
                counts.len() - 1
            });
            let entry = &mut counts[i];
            entry.count += 1;
            if !entry.label.split('・').any(|l| l == source) {
                if !entry.label.is_empty() {
                    entry.label.push('・');
                }
                entry.label.push_str(source);
            }
            if self.color_filter.as_ref().is_none_or(|f| f.contains(&key)) {
                kept.push(row);
            }
        }
        // 色のない行は最後に。残している色で今はない色も、外せるように 0 行で出す
        counts.sort_by_key(|c| c.color.is_empty());
        if let Some(filter) = &self.color_filter {
            for color in filter {
                if !counts.iter().any(|c| &c.color == color) {
                    let label = if color.is_empty() { "色なし" } else { "今はない色" };
                    counts.push(ColorCount { color: color.clone(), label: label.into(), count: 0, checked: false });
                }
            }
            for c in &mut counts {
                c.checked = filter.contains(&c.color);
            }
        }
        self.color_counts = counts;
        match self.active_aux() {
            None => self.rows = kept.into_iter().map(|r| r as isize).collect(),
            Some(aux) => {
                // 補助の行は変化フィルタ・色の絞り込みに関係なくいつも残す。
                let keep: HashSet<usize> = kept.into_iter().collect();
                self.rows = aux.view.order.iter().copied().filter(|&r| r < 0 || keep.contains(&(r as usize))).collect();
            }
        }
    }

    /// 元の行 source の色と、その付き方（手で塗った色 ＞ 試験パターンの色 ＞ ルールの色）。
    fn source_color(&self, source: usize) -> Option<(&str, &str)> {
        if let Some(color) = self.manual_colors.get(&source) {
            return Some((color, "手動"));
        }
        if let Some(color) = self.pattern_rows.get(&source) {
            return Some((color, "試験パターン"));
        }
        let (name, color) = &self.rules[(*self.rule_hits.get(source)?)?];
        Some((color, name))
    }

    // ---- 表示上の位置と元の位置 ----

    pub fn row_count(&self) -> usize {
        self.rows.len()
    }

    pub fn column_count(&self) -> usize {
        self.columns.len()
    }

    pub fn fixed_column_count(&self) -> usize {
        FIXED_COLUMN_COUNT.min(self.columns.len())
    }

    /// 元の列番号。補助の列なら負の数（!補助の列番号）。
    pub fn source_column(&self, view_column: usize) -> isize {
        self.columns[view_column]
    }

    pub fn view_column(&self, source_column: isize) -> Option<usize> {
        self.columns.iter().position(|&c| c == source_column)
    }

    /// 元の行番号。補助の行なら負の数（!補助の行番号）。
    pub fn source_row(&self, view_row: usize) -> isize {
        self.rows[view_row]
    }

    pub fn is_aux_row(&self, view_row: usize) -> bool {
        self.rows[view_row] < 0
    }

    pub fn is_aux_column(&self, view_column: usize) -> bool {
        self.columns[view_column] < 0
    }

    /// 表示しているメインの行の数（差し込んだ補助の行は数えない）。
    pub fn visible_row_count(&self) -> usize {
        self.rows.iter().filter(|&&r| r >= 0).count()
    }

    /// 表示している補助の行の数。
    pub fn aux_row_count(&self) -> usize {
        if self.active_aux().is_none() {
            return 0;
        }
        self.rows.iter().filter(|&&r| r < 0).count()
    }

    /// 元の行 source_row が表示されていれば、その表示上の行。
    pub fn view_row_of(&self, source_row: usize) -> Option<usize> {
        let target = source_row as isize;
        self.rows.iter().position(|&r| r == target)
    }

    /// 元の行番号が start 以上の最初の表示上の行（つなげた表でファイルの先頭へ移るとき）。
    pub fn first_view_row_from(&self, start: usize) -> Option<usize> {
        self.rows.iter().position(|&r| r >= 0 && r as usize >= start)
    }

    // ---- 中身 ----

    pub fn column_name(&self, view_column: usize) -> &str {
        self.source_name(self.columns[view_column])
    }

    pub fn japanese_name(&self, view_column: usize) -> &str {
        self.names.lookup(self.column_name(view_column))
    }

    /// 列見出しの 2 段（上：日本語名、下：画面に出す列名。補助の列は頭の文字を付ける）。
    pub fn header(&self, view_column: usize) -> (String, String) {
        let name = self.column_name(view_column);
        let mut shown = show_column_name(name);
        if self.is_aux_column(view_column) {
            if let Some(aux) = &self.aux {
                shown = format!("{}{shown}", aux.view.settings.header_prefix);
            }
        }
        (self.names.lookup(name).to_owned(), shown)
    }

    /// 列見出しのツールチップ。
    pub fn header_tooltip(&self, view_column: usize) -> String {
        let name = self.column_name(view_column);
        let japanese = self.japanese_name(view_column);
        let label = if japanese.is_empty() { name.to_owned() } else { format!("{japanese}（{name}）") };
        if self.is_aux_column(view_column) {
            format!("補助 CSV の列: {label}")
        } else {
            label
        }
    }

    pub fn cell_text(&self, view_row: usize, view_column: usize) -> &str {
        let row = self.rows[view_row];
        let column = self.columns[view_column];
        if row >= 0 {
            return if column >= 0 { self.data.cell(row as usize, column as usize) } else { "" };
        }
        let Some(aux) = &self.aux else { return "" };
        let aux_row = &aux.table.rows[!row as usize];
        if column < 0 {
            &aux_row[!column as usize]
        } else if column as usize == aux.view.main_key {
            &aux_row[aux.view.aux_key]
        } else {
            ""
        }
    }

    /// その行にもともとない列のセル（補助の行のメインの列、メインの行の補助の列、つなげた表でそのファイルにない列）。
    pub fn is_absent(&self, view_row: usize, view_column: usize) -> bool {
        let row = self.rows[view_row];
        let column = self.columns[view_column];
        if row >= 0 {
            if column < 0 {
                return true;
            }
            return self.data.missing_in_file(row as usize, column as usize);
        }
        column >= 0 && self.aux.as_ref().is_none_or(|a| column as usize != a.view.main_key)
    }

    /// 変化フィルタか強調がオンで、このセルが比べる列にあり、上の行から値が変わっていれば true。
    pub fn is_changed_cell(&self, view_row: usize, view_column: usize) -> bool {
        let column = self.columns[view_column];
        if column < 0 || !self.change_columns.contains(&(column as usize)) {
            return false;
        }
        let row = self.rows[view_row];
        row >= 0 && self.column_flags(column as usize)[row as usize] == 1
    }

    /// 数値の列なら true（右寄せにする）。補助の列は左寄せ。
    pub fn is_numeric(&self, view_column: usize) -> bool {
        let column = self.columns[view_column];
        if column < 0 {
            return false;
        }
        let column = column as usize;
        *self.numeric[column].get_or_init(|| self.data.is_numeric(column))
    }

    /// 行の背景色。手でつけた色 ＞ 試験パターンの色 ＞ ルールの色。補助の行には色をつけない。
    pub fn row_color(&self, view_row: usize) -> Option<&str> {
        let source = self.rows[view_row];
        if source < 0 {
            return None;
        }
        self.source_color(source as usize).map(|(color, _)| color)
    }

    /// 行の背景色と、その上で読みやすい文字色。
    pub fn row_colors(&self, view_row: usize) -> Option<(&str, &'static str)> {
        self.row_color(view_row).map(|bg| (bg, text_color_for(bg)))
    }

    /// 行番号の欄の文字。メインはファイルでの行番号、補助は頭の文字＋補助の通し番号。
    pub fn row_label(&self, view_row: usize) -> String {
        let row = self.rows[view_row];
        if row >= 0 {
            return (row + 1).to_string();
        }
        let prefix = self.aux.as_ref().map_or("", |a| a.view.settings.row_prefix.as_str());
        format!("{prefix}{}", !row + 1)
    }

    /// 行番号の欄のツールチップ（補助の行だけ）。
    pub fn row_tooltip(&self, view_row: usize) -> Option<String> {
        let row = self.rows[view_row];
        let aux = self.aux.as_ref()?;
        if row >= 0 {
            return None;
        }
        let (file_name, number) = &aux.table.origins[!row as usize];
        Some(format!("補助 CSV: {file_name} の {number} 件目（見出しの行を除く）"))
    }

    /// セルのツールチップ（長い文字か改行を含むときだけ）。
    pub fn cell_tooltip(&self, view_row: usize, view_column: usize) -> Option<&str> {
        let text = self.cell_text(view_row, view_column);
        (text.chars().count() >= TOOLTIP_MIN_LENGTH || text.contains('\n')).then_some(text)
    }

    // ---- コピー ----

    /// 選択範囲をタブ区切りにする。範囲が 1 つならその四角、複数なら外枠の中で選ばれていないセルは空欄。
    pub fn selected_tsv(&self, ranges: &[CellRange]) -> String {
        let ranges: Vec<CellRange> = ranges
            .iter()
            .filter(|r| r.top <= r.bottom && r.left <= r.right && r.top < self.row_count() && r.left < self.column_count())
            .map(|r| CellRange {
                bottom: r.bottom.min(self.row_count() - 1),
                right: r.right.min(self.column_count() - 1),
                ..*r
            })
            .collect();
        if ranges.is_empty() {
            return String::new();
        }
        let rows: BTreeSet<usize> = ranges.iter().flat_map(|r| r.top..=r.bottom).collect();
        let columns: BTreeSet<usize> = ranges.iter().flat_map(|r| r.left..=r.right).collect();
        let single = ranges.len() == 1;
        let selected = |row: usize, column: usize| {
            ranges.iter().any(|r| r.top <= row && row <= r.bottom && r.left <= column && column <= r.right)
        };
        to_tsv(rows.iter().map(|&row| {
            let columns = &columns;
            columns.iter().map(move |&c| if single || selected(row, c) { self.cell_text(row, c) } else { "" })
        }))
    }

    /// 列幅を決めるための、先頭の行の中でいちばん幅を取りそうな文字列（1 行目だけ）。全角は 2 文字分と数える。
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
    use crate::aux_csv::{build_aux_view, AuxSettings};
    use crate::coloring::Condition;
    use crate::table::Table;

    fn result(rows: &[&[&str]]) -> Arc<LoadResult> {
        let rows: Vec<Vec<&str>> = rows.iter().map(|r| r.to_vec()).collect();
        let columns = rows.first().map_or(0, |r| r.len());
        Arc::new(LoadResult { table: Table::from_rows(&rows, columns), ..Default::default() })
    }

    // Python 版 test_change_filter の RAW。先頭 3 列は固定列。tick は毎行変わる。
    const RAW: &[&[&str]] = &[
        &["no", "time", "label", "tick", "speed", "mode", "note"],
        &["1", "t1", "a", "100", "1,000", "ON", ""],
        &["2", "t2", "b", "101", "1000", "ON", ""],
        &["3", "t3", "c", "102", "1000.0", "OFF", ""],
        &["4", "t4", "d", "103", "1000", "OFF", ""],
        &["5", "t5", "e", "104", "1200", "OFF", "x"],
        &["6", "t6", "f", "105", "1200", "OFF", ""],
    ];

    fn view(rows: &[&[&str]]) -> TableView {
        TableView::new(Data::Single(result(rows)), Arc::new(ColumnNames::default()), &[], false, &[])
    }

    fn set(names: &[&str]) -> Excluded {
        Some(names.iter().map(|s| s.to_string()).collect())
    }

    fn shown_rows(view: &TableView) -> Vec<isize> {
        (0..view.row_count()).map(|r| view.source_row(r)).collect()
    }

    fn names(view: &TableView) -> Vec<&str> {
        (0..view.column_count()).map(|c| view.column_name(c)).collect()
    }

    #[test]
    fn change_filter_and_highlight() {
        let mut v = view(RAW);
        v.set_view("", set(&[]), None);
        assert_eq!(shown_rows(&v), [0, 1, 2, 3, 4, 5]); // tick のせいで全部
        v.set_view("", set(&["tick"]), None);
        assert_eq!(shown_rows(&v), [0, 2, 4, 5]);
        v.set_view("NOTE", set(&["tick"]), None); // 表示している列（note）だけを比べる
        assert_eq!(shown_rows(&v), [0, 4, 5]);
        assert_eq!(names(&v), ["no", "time", "label", "note"]);

        let mut v = view(RAW);
        v.set_view("", None, set(&["tick"]));
        assert_eq!(shown_rows(&v), [0, 1, 2, 3, 4, 5]); // 強調は行を減らさない
        let (speed, tick, mode) = (4, 3, 5);
        assert!(v.is_changed_cell(4, speed));
        assert!(!v.is_changed_cell(1, speed)); // 1,000 と 1000 は同じ
        assert!(v.is_changed_cell(2, mode));
        assert!(!v.is_changed_cell(1, tick)); // 除外した列
        assert!(!v.is_changed_cell(0, speed)); // 先頭の行
        v.set_view("", None, None);
        assert!(!v.is_changed_cell(4, speed));
    }

    #[test]
    fn only_priority_limits_change_filter() {
        let mut v = view(RAW);
        v.set_priority(&["mode".into(), "tick".into()], true);
        assert_eq!(names(&v), ["no", "time", "label", "mode", "tick"]);
        v.set_view("", set(&["tick"]), None);
        assert_eq!(shown_rows(&v), [0, 2]);
        v.set_priority(&["mode".into(), "tick".into()], false);
        assert_eq!(shown_rows(&v), [0, 2, 4, 5]);
        assert_eq!(*names(&v).last().unwrap(), "note");
    }

    #[test]
    fn filter_matches_japanese_names_and_casefold() {
        let rows: &[&[&str]] = &[&["id", "date", "name", "city", "score", "memo"], &["1", "d1", "Bob", "Tokyo", "10", "x"]];
        let mut v = view(rows);
        v.set_view("CIT", None, None);
        assert_eq!(names(&v), ["id", "date", "name", "city"]);
        v.set_names(Arc::new(ColumnNames::new(vec![("score".into(), "得点".into())])));
        v.set_view("得", None, None);
        assert_eq!(names(&v), ["id", "date", "name", "score"]);
        v.set_view("zzz", None, None);
        assert_eq!(names(&v), ["id", "date", "name"]);
        assert_eq!(v.header_tooltip(0), "id");
    }

    #[test]
    fn colors_manual_pattern_rule() {
        let rows: &[&[&str]] = &[&["id", "date", "name", "city"], &["1", "a", "b", "osaka"], &["2", "a", "b", "x"], &["3", "a", "b", "y"]];
        let rules = vec![ColorRule {
            name: "全部".into(),
            color: "#cccccc".into(),
            conditions: vec![Condition::new("id", "not_empty", "", "")],
            enabled: true,
            match_any: false,
        }];
        let mut v = TableView::new(Data::Single(result(rows)), Arc::new(ColumnNames::default()), &[], false, &rules);
        v.set_manual_colors(HashMap::from([(0, "#ff0000".into())]));
        v.set_pattern(HashMap::from([(0, "#00ff00".into()), (1, "#00ff00".into())]));
        assert_eq!(v.row_colors(0), Some(("#ff0000", "#ffffff")));
        assert_eq!(v.row_color(1), Some("#00ff00"));
        assert_eq!(v.row_color(2), Some("#cccccc"));
        v.set_view("zzz", None, None); // 列が減っても色は行に付いていく
        assert_eq!(v.row_color(2), Some("#cccccc"));
    }

    fn colors(set: &[&str]) -> ColorFilter {
        Some(set.iter().map(|s| s.to_string()).collect())
    }

    fn counts(v: &TableView) -> Vec<(&str, &str, usize, bool)> {
        v.color_counts().iter().map(|c| (c.color.as_str(), c.label.as_str(), c.count, c.checked)).collect()
    }

    #[test]
    fn color_filter_keeps_rows_of_chosen_colors() {
        let rows: &[&[&str]] =
            &[&["id", "date", "name", "city"], &["1", "a", "b", "osaka"], &["2", "a", "b", "x"], &["3", "a", "b", "osaka"], &["4", "a", "b", "y"]];
        let rules = vec![ColorRule {
            name: "大阪".into(),
            color: "#CCCCCC".into(),
            conditions: vec![Condition::new("city", "equals", "osaka", "")],
            enabled: true,
            match_any: false,
        }];
        let mut v = TableView::new(Data::Single(result(rows)), Arc::new(ColumnNames::default()), &[], false, &rules);
        v.set_manual_colors(HashMap::from([(1, "#FF0000".into()), (2, "#cccccc".into())]));
        // 出てきた順。色のない行は最後。同じ色は付き方が違ってもまとめる（大文字小文字も区別しない）
        assert_eq!(counts(&v), [("#cccccc", "大阪・手動", 2, false), ("#ff0000", "手動", 1, false), ("", "色なし", 1, false)]);
        assert_eq!(shown_rows(&v), [0, 1, 2, 3]);

        v.set_color_filter(colors(&["#CCCCCC"]));
        assert_eq!(shown_rows(&v), [0, 2]);
        assert_eq!(counts(&v)[0], ("#cccccc", "大阪・手動", 2, true));
        v.set_color_filter(colors(&["#ff0000", ""]));
        assert_eq!(shown_rows(&v), [1, 3]);

        // 色が変われば行も選び直す。残している色がなくなっても 0 行で一覧に残す
        v.set_manual_colors(HashMap::new());
        assert_eq!(shown_rows(&v), [1, 3]);
        assert_eq!(counts(&v), [("#cccccc", "大阪", 2, false), ("", "色なし", 2, true), ("#ff0000", "今はない色", 0, true)]);

        // 変化した行だけと一緒なら、両方に当てはまる行だけ。数は変化した行だけのあとで数える
        let rows: &[&[&str]] = &[&["id", "date", "name", "v"], &["1", "a", "b", "1"], &["2", "a", "b", "1"], &["3", "a", "b", "2"]];
        let mut v = view(rows);
        v.set_manual_colors(HashMap::from([(1, "#ff0000".into()), (2, "#ff0000".into())]));
        v.set_view("", set(&[]), None);
        v.set_color_filter(colors(&["#ff0000"]));
        assert_eq!(shown_rows(&v), [2]);
        assert_eq!(counts(&v), [("#ff0000", "手動", 1, true), ("", "色なし", 1, false)]);
        v.set_color_filter(None);
        assert_eq!(shown_rows(&v), [0, 2]);
    }

    #[test]
    fn aux_rows_and_columns() {
        let main: &[&[&str]] = &[&["date", "a", "b", "v"], &["1", "x", "y", "10"], &["3", "x", "y", "30"]];
        let aux = AuxTable {
            columns: vec!["date".into(), "event".into()],
            rows: vec![vec!["2".into(), "E2".into()], vec!["4".into(), "E4".into()]],
            origins: vec![("event_1.csv".into(), 1), ("event_1.csv".into(), 2)],
            ..Default::default()
        };
        let settings = AuxSettings { header_prefix: "補:".into(), ..AuxSettings::default() };
        let mut v = view(main);
        let aux_view = build_aux_view(v.data(), &aux, &settings, None, true);
        v.set_aux(Some(ActiveAux { table: Arc::new(aux), view: aux_view }));
        assert_eq!(shown_rows(&v), [0, !0, 1, !1]);
        assert_eq!(names(&v), ["date", "a", "b", "event", "v"]);
        assert_eq!(v.header(3).1, "補:event");
        assert_eq!(v.cell_text(1, 0), "2"); // 補助の行のキー列
        assert_eq!(v.cell_text(1, 3), "E2");
        assert!(v.is_absent(1, 1) && !v.is_absent(1, 0) && v.is_absent(0, 3));
        assert_eq!(v.row_label(1), "補1");
        assert_eq!(v.row_tooltip(1).unwrap(), "補助 CSV: event_1.csv の 1 件目（見出しの行を除く）");
        assert_eq!((v.visible_row_count(), v.aux_row_count()), (2, 2));
        v.set_view("", set(&[]), None); // 補助の行は変化フィルタに関係なく残す
        assert_eq!(v.aux_row_count(), 2);
        v.set_color_filter(Some(["#123456".to_string()].into())); // 色の絞り込みでも残す
        assert_eq!(shown_rows(&v), [!0, !1]);
    }

    #[test]
    fn selected_tsv_like_python() {
        let rows: &[&[&str]] = &[
            &["id", "date", "name", "city", "score", "memo"],
            &["1", "d1", "Bob", "Tokyo", "10", "x"],
            &["2", "d2", "alice", "Osaka", "", "y"],
        ];
        let v = view(rows);
        let one = CellRange { top: 0, bottom: 1, left: 3, right: 4 };
        assert_eq!(v.selected_tsv(&[one]), "Tokyo\t10\r\nOsaka\t");
        let row = CellRange { top: 1, bottom: 1, left: 0, right: 5 };
        assert_eq!(v.selected_tsv(&[row]), "2\td2\talice\tOsaka\t\ty");
        let a = CellRange { top: 0, bottom: 0, left: 0, right: 0 };
        let b = CellRange { top: 1, bottom: 1, left: 1, right: 1 };
        assert_eq!(v.selected_tsv(&[a, b]), "1\t\r\n\td2");
        assert_eq!(v.selected_tsv(&[]), "");
    }

    #[test]
    fn widest_sample_and_numeric() {
        let rows: &[&[&str]] = &[&["no", "text", "num"], &["1", "long text", "1,000"], &["2", "日本語の長い文", ""]];
        let v = view(rows);
        assert_eq!(v.widest_sample(1, 50), "日本語の長い文");
        assert_eq!(v.widest_sample(1, 1), "long text");
        assert!(v.is_numeric(0) && v.is_numeric(2) && !v.is_numeric(1));
    }
}
