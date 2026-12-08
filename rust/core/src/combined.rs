//! 全ファイルを番号の順に縦につなげて 1 つの表にする。Python 版の combined.py に当たる。
//!
//! 列は全ファイルの列を合わせ、初めて出てきた順に並べる（同じ名前の列が 1 つのファイルに
//! 2 つあれば、2 つ目は別の列として足す）。その列がないファイルの行のセルは空欄で、
//! CombinedPart::has_column で「そのファイルにある列」がわかる（画面では灰色にする）。
//!
//! Python 版と違い、セルはコピーしない。ファイルごとの表（Arc<LoadResult>）をそのまま並べて引く。

use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use crate::loader::{delimiter_name, load_csv, CsvFileEntry, LoadResult};
use crate::sync::Locked;
use crate::table::{duplicate_name_warning, numeric_scan, values_differ, Grid};

/// つなげた表の中の 1 ファイル分。
#[derive(Debug, Clone)]
pub struct CombinedPart {
    pub entry: CsvFileEntry,
    pub result: Arc<LoadResult>,
    /// つなげた表での先頭の行番号
    pub start: usize,
    pub row_count: usize,
    /// つなげた表の列番号 → このファイルの列番号（その列がなければ None）
    source: Vec<Option<usize>>,
    all_columns: bool,
}

impl CombinedPart {
    /// つなげた表の列 column がこのファイルにあるか。
    pub fn has_column(&self, column: usize) -> bool {
        self.source[column].is_some()
    }

    /// 全部の列があるか（Python 版の present is None）。
    pub fn has_all_columns(&self) -> bool {
        self.all_columns
    }
}

#[derive(Debug, Clone, Default)]
pub struct CombinedTable {
    pub columns: Vec<String>,
    pub parts: Vec<CombinedPart>,
    pub warnings: Vec<String>,
    /// ファイルごとの文字コードのまとめ（全部同じならその 1 つ、違えば「・」で並べる）
    pub encoding: String,
    /// ファイルごとの区切り文字のまとめ（呼び方で）
    pub delimiter: String,
    row_count: usize,
    starts: Vec<usize>,
}

impl CombinedTable {
    pub fn cell_count(&self) -> usize {
        self.row_count * self.columns.len()
    }

    /// つなげた表の行番号 row がどのファイルの行か（parts の番号）。
    pub fn part_index(&self, row: usize) -> usize {
        self.starts.partition_point(|&s| s <= row).saturating_sub(1)
    }

    /// つなげた表の行番号 row の (parts の番号, そのファイルでの行番号)。
    pub fn locate(&self, row: usize) -> (usize, usize) {
        let index = self.part_index(row);
        (index, row - self.parts[index].start)
    }

    /// 行 row の列 column が、そのファイルにない列か（画面では灰色）。
    pub fn is_absent(&self, row: usize, column: usize) -> bool {
        !self.parts[self.part_index(row)].has_column(column)
    }
}

impl Grid for CombinedTable {
    fn columns(&self) -> &[String] {
        &self.columns
    }

    fn row_count(&self) -> usize {
        self.row_count
    }

    fn cell(&self, row: usize, column: usize) -> &str {
        let (index, local) = self.locate(row);
        let part = &self.parts[index];
        match part.source[column] {
            Some(source) => part.result.table.cell(local, source),
            None => "",
        }
    }

    /// ファイルごとに調べる（そのファイルにない列は空欄なので数えない）。
    fn is_numeric(&self, column: usize) -> bool {
        let mut any_value = false;
        for part in &self.parts {
            if let Some(source) = part.source[column] {
                match numeric_scan(part.result.table.column_cells(source)) {
                    None => return false,
                    Some(any) => any_value |= any,
                }
            }
        }
        any_value
    }

    /// ファイルの中はファイルごとに計算し、ファイルの境目の行だけ前のファイルの最後の行と比べる。
    fn changed_flags(&self, column: usize) -> Vec<u8> {
        let mut flags = Vec::with_capacity(self.row_count);
        for part in &self.parts {
            if part.row_count == 0 {
                continue;
            }
            match part.source[column] {
                Some(source) => flags.extend(part.result.table.changed_flags(source)),
                None => flags.resize(flags.len() + part.row_count, 0),
            }
            if part.start > 0 {
                flags[part.start] = values_differ(self.cell(part.start - 1, column), self.cell(part.start, column)) as u8;
            }
        }
        flags
    }
}

/// 全ファイルの列を初めて出てきた順に合わせる。戻り値は (列名, ファイルごとの列番号の対応)。
fn union_columns<'a>(columns_per_file: impl IntoIterator<Item = &'a [String]>) -> (Vec<String>, Vec<Vec<usize>>) {
    let mut names: Vec<String> = Vec::new();
    let mut found: HashMap<(&str, usize), usize> = HashMap::new();
    let mut mappings = Vec::new();
    for columns in columns_per_file {
        let mut seen: HashMap<&str, usize> = HashMap::new();
        let mut mapping = Vec::with_capacity(columns.len());
        for name in columns {
            let count = seen.entry(name).or_insert(0);
            let key = (name.as_str(), *count); // 同じ名前の 2 つ目は別の列
            *count += 1;
            let index = *found.entry(key).or_insert_with(|| {
                names.push(name.clone());
                names.len() - 1
            });
            mapping.push(index);
        }
        mappings.push(mapping);
    }
    (names, mappings)
}

/// 全部同じならその 1 つ、違えば初めて出てきた順に「・」で並べる。
fn summary(values: impl IntoIterator<Item = String>) -> String {
    let mut unique: Vec<String> = Vec::new();
    for value in values {
        if !unique.contains(&value) {
            unique.push(value);
        }
    }
    unique.join("・")
}

/// 読み込んだファイルを番号の順（loaded の順）につなげる。
pub fn combine_results(loaded: Vec<(CsvFileEntry, Arc<LoadResult>)>) -> CombinedTable {
    let (names, mappings) = union_columns(loaded.iter().map(|(_, r)| r.table.columns.as_slice()));
    let width = names.len();
    let mut parts = Vec::with_capacity(loaded.len());
    let mut warnings = Vec::new();
    let mut start = 0;
    let with_rows: Vec<&LoadResult> = loaded.iter().map(|(_, r)| r.as_ref()).filter(|r| r.table.column_count() > 0).collect();
    let encoding = summary(with_rows.iter().map(|r| r.encoding.clone()));
    let delimiter = summary(with_rows.iter().map(|r| delimiter_name(r.delimiter)));
    for ((entry, result), mapping) in loaded.into_iter().zip(mappings) {
        let mut source = vec![None; width];
        for (file_column, &column) in mapping.iter().enumerate() {
            source[column] = Some(file_column);
        }
        let name = entry.path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        let mut file_warnings = result.warnings.clone();
        file_warnings.extend(duplicate_name_warning(&result.table.columns));
        warnings.extend(file_warnings.iter().map(|w| format!("{name}: {w}")));
        let row_count = result.table.row_count();
        parts.push(CombinedPart { entry, result, start, row_count, all_columns: mapping.len() == width, source });
        start += row_count;
    }
    let starts = parts.iter().map(|p| p.start).collect();
    CombinedTable { columns: names, parts, warnings, encoding, delimiter, row_count: start, starts }
}

/// まだ読んでいないファイル（None）を並列に読んでからつなげる。中止されたら None。
///
/// progress(読み終わった数, 全部の数) は読み終わるたびに呼ぶ（呼ぶスレッドは決まっていない）。
pub fn load_and_combine(
    items: Vec<(CsvFileEntry, Option<Arc<LoadResult>>)>,
    progress: &(dyn Fn(usize, usize) + Sync),
    cancelled: &AtomicBool,
) -> Option<CombinedTable> {
    let total = items.len();
    let done = AtomicUsize::new(items.iter().filter(|(_, r)| r.is_some()).count());
    progress(done.load(Ordering::Relaxed), total);
    let slots: Vec<Mutex<Option<Arc<LoadResult>>>> = items.iter().map(|(_, r)| Mutex::new(r.clone())).collect();
    let todo: Vec<usize> = (0..total).filter(|&i| items[i].1.is_none()).collect();
    let next = AtomicUsize::new(0);
    let workers = std::thread::available_parallelism().map_or(4, |n| n.get()).min(todo.len().max(1));
    std::thread::scope(|scope| {
        for _ in 0..workers {
            scope.spawn(|| loop {
                if cancelled.load(Ordering::Relaxed) {
                    return;
                }
                let Some(&index) = todo.get(next.fetch_add(1, Ordering::Relaxed)) else { return };
                let result = Arc::new(load_csv(&items[index].0.path));
                *slots[index].locked() = Some(result);
                progress(done.fetch_add(1, Ordering::Relaxed) + 1, total);
            });
        }
    });
    if cancelled.load(Ordering::Relaxed) {
        return None;
    }
    let loaded = items
        .into_iter()
        .zip(slots)
        .map(|((entry, _), slot)| (entry, slot.into_inner().unwrap().expect("読み込み済み")))
        .collect();
    Some(combine_results(loaded))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::table::Table;
    use std::path::PathBuf;

    fn result(rows: &[&[&str]]) -> Arc<LoadResult> {
        let width = rows.iter().map(|r| r.len()).max().unwrap_or(0);
        let rows: Vec<Vec<&str>> = rows.iter().map(|r| r.to_vec()).collect();
        Arc::new(LoadResult {
            table: Table::from_rows(&rows, width),
            encoding: "UTF-8".into(),
            delimiter: b',',
            warnings: vec![],
        })
    }

    fn entry(number: u128) -> CsvFileEntry {
        CsvFileEntry { number, path: PathBuf::from(format!("OC_{number}.csv")) }
    }

    fn rows(table: &CombinedTable) -> Vec<Vec<&str>> {
        (0..table.row_count()).map(|r| (0..table.column_count()).map(|c| table.cell(r, c)).collect()).collect()
    }

    fn present(part: &CombinedPart) -> Option<Vec<usize>> {
        (!part.has_all_columns()).then(|| (0..part.source.len()).filter(|&c| part.has_column(c)).collect())
    }

    #[test]
    fn same_columns_are_stacked_in_order() {
        let table = combine_results(vec![
            (entry(1), result(&[&["a", "b"], &["1", "x"], &["2", "y"]])),
            (entry(2), result(&[&["a", "b"], &["3", "z"]])),
        ]);
        assert_eq!(table.columns, ["a", "b"]);
        assert_eq!(rows(&table), [["1", "x"], ["2", "y"], ["3", "z"]]);
        let parts: Vec<_> = table.parts.iter().map(|p| (p.start, p.row_count, present(p))).collect();
        assert_eq!(parts, [(0, 2, None), (2, 1, None)]);
        assert_eq!((table.part_index(1), table.part_index(2)), (0, 1));
        assert_eq!((table.encoding.as_str(), table.delimiter.as_str()), ("UTF-8", "カンマ"));
    }

    #[test]
    fn columns_are_united_in_first_seen_order() {
        let table = combine_results(vec![
            (entry(1), result(&[&["id", "a", "b"], &["1", "x", "y"]])),
            (entry(2), result(&[&["id", "c", "a"], &["2", "z", "w"]])),
        ]);
        assert_eq!(table.columns, ["id", "a", "b", "c"]);
        assert_eq!(rows(&table), [["1", "x", "y", ""], ["2", "w", "", "z"]]);
        assert_eq!(present(&table.parts[0]), Some(vec![0, 1, 2]));
        assert_eq!(present(&table.parts[1]), Some(vec![0, 1, 3]));
        assert!(table.is_absent(1, 2) && !table.is_absent(0, 2));
    }

    #[test]
    fn same_name_twice_in_a_file_stays_two_columns_and_is_warned() {
        let table = combine_results(vec![
            (entry(1), result(&[&["a", "a"], &["1", "2"]])),
            (entry(2), result(&[&["a"], &["3"]])),
        ]);
        assert_eq!(table.columns, ["a", "a"]);
        assert_eq!(rows(&table), [["1", "2"], ["3", ""]]);
        assert!(table.warnings.iter().any(|w| w.starts_with("OC_1.csv: 同じ名前の列")));
    }

    #[test]
    fn changes_compare_across_file_boundary() {
        let table = combine_results(vec![
            (entry(1), result(&[&["k", "f", "x", "v"], &["1", "", "", "a"], &["2", "", "", "a"]])),
            (entry(2), result(&[&["k", "f", "x", "v"], &["3", "", "", "a"], &["4", "", "", "b"]])),
        ]);
        // 2 つ目のファイルの先頭の行は、前のファイルの最後の行と比べる（同じ値なので変化なし）。
        assert_eq!(table.row_order(Some(&table.compared_columns([]))), [0, 3]);
    }

    #[test]
    fn changed_flags_match_cell_by_cell_comparison() {
        let table = combine_results(vec![
            (entry(1), result(&[&["a", "b"], &["1", "x"], &["1,000", "x"]])),
            (entry(2), result(&[&["a"]])),
            (entry(3), result(&[&["b", "a"], &["y", "1000"], &["y", "2"]])),
            (entry(4), result(&[&["c"], &["z"]])),
        ]);
        for column in 0..table.column_count() {
            let mut expected = vec![0u8; table.row_count()];
            for row in 1..table.row_count() {
                expected[row] = values_differ(table.cell(row - 1, column), table.cell(row, column)) as u8;
            }
            assert_eq!(table.changed_flags(column), expected, "column {column}");
        }
        assert_eq!(table.locate(2), (2, 0)); // 行のないファイルは飛ばす
    }

    #[test]
    fn is_numeric_matches_cell_by_cell_check() {
        let table = combine_results(vec![
            (entry(1), result(&[&["a", "b", "c"], &["1", "x", ""], &["1,000", "2", ""]])),
            (entry(2), result(&[&["a"]])),
            (entry(3), result(&[&["b", "a", "d"], &["3", "1000", " "], &["3", "y", ""]])),
            (entry(4), result(&[&["c", "e"], &["", "5"], &["", "5"]])),
        ]);
        for column in 0..table.column_count() {
            let values: Vec<&str> = (0..table.row_count())
                .map(|row| table.cell(row, column))
                .filter(|cell| !crate::text::is_blank(cell))
                .collect();
            let expected = !values.is_empty() && values.iter().all(|v| crate::text::to_number(v).is_some());
            assert_eq!(table.is_numeric(column), expected, "column {}", table.columns()[column]);
        }
        // a は y があるので数値でない。b は x があるので数値でない。c・d は空欄だけ。e は数値
        let numeric: Vec<bool> = (0..table.column_count()).map(|c| table.is_numeric(c)).collect();
        assert_eq!(numeric, [false, false, false, false, true]);
    }

    #[test]
    fn load_reads_missing_files_and_can_be_cancelled() {
        let dir = tempfile::tempdir().unwrap();
        let mut items = Vec::new();
        for n in 1..=5u128 {
            let path = dir.path().join(format!("OC_{n}.csv"));
            std::fs::write(&path, format!("id,v\n{n},a\n")).unwrap();
            let loaded = (n == 3).then(|| result(&[&["id", "v"], &["three", "b"]]));
            items.push((CsvFileEntry { number: n, path }, loaded));
        }
        let calls = Mutex::new(Vec::new());
        let progress = |done: usize, total: usize| calls.locked().push((done, total));
        let table = load_and_combine(items.clone(), &progress, &AtomicBool::new(false)).unwrap();
        let ids: Vec<&str> = (0..table.row_count()).map(|r| table.cell(r, 0)).collect();
        assert_eq!(ids, ["1", "2", "three", "4", "5"]);
        assert_eq!(calls.locked().iter().map(|c| c.0).max(), Some(5));
        assert!(load_and_combine(items, &|_, _| {}, &AtomicBool::new(true)).is_none());
    }
}
