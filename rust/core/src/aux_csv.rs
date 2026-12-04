//! 補助 CSV の差し込み。Python 版の aux_csv.py（と table_model.py の build_aux_view）に当たる。
//!
//! 補助 CSV は開いたフォルダの直下にある、設定で決めた名前のファイル。名前に # があれば
//! （例: event_#.csv）、当てはまるファイルを番号の順につなげて 1 つの補助 CSV として扱う。
//!
//! メインの表の行の間に、補助の行をキーの値の順で差し込む。メインの表は並べ替えない
//! （もともとキーの順に並んでいる前提）。上から見て、キーが補助の行より大きくなる最初の
//! メインの行の手前に差し込む。キーが同じなら補助の行はメインの行の後ろ。
//!
//! 差し込んだ行の並びは、メインなら 0 以上、補助なら負の数（補助の j 番目は !j = -(j+1)）で表す。

use std::cmp::Ordering;
use std::path::Path;

use crate::loader::{check_file_pattern, discover_files, load_csv};
use crate::table::{duplicate_name_warning, find_column, find_columns, show_column_name, Grid, Table};
use crate::text::{casefold, is_blank, py_strip, to_number};

pub const DEFAULT_ROW_PREFIX: &str = "補";

#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AuxSettings {
    pub file_name: String,
    /// メインのキー列名。空なら aux_key と同じ名前の列、なければ 1 列目
    pub main_key: String,
    /// 補助のキー列名。空なら main_key と同じ名前の列、なければ 1 列目
    pub aux_key: String,
    /// 補助の列の見出しの頭に付ける文字
    pub header_prefix: String,
    /// 補助の行の行番号の頭に付ける文字
    pub row_prefix: String,
    /// 表示しない補助の列名
    pub hidden_columns: Vec<String>,
}

impl Default for AuxSettings {
    fn default() -> Self {
        Self {
            file_name: String::new(),
            main_key: String::new(),
            aux_key: String::new(),
            header_prefix: String::new(),
            row_prefix: DEFAULT_ROW_PREFIX.into(),
            hidden_columns: Vec::new(),
        }
    }
}

/// 補助 CSV のファイル名がおかしければ理由を返す。空欄は「使わない」なので正しい。
pub fn check_aux_file_name(name: &str) -> Option<String> {
    let name = py_strip(name);
    if name.is_empty() {
        return None;
    }
    if name.contains('#') {
        return check_file_pattern(name);
    }
    if name.chars().any(|ch| "\\/:*?\"<>|".contains(ch)) {
        return Some("ファイル名に使えない文字（\\ / : * ? \" < > |）が入っています".into());
    }
    None
}

/// つなげた補助 CSV。rows は columns と同じ数の列に空欄で埋めてある。
#[derive(Debug, Clone, Default)]
pub struct AuxTable {
    pub columns: Vec<String>,
    pub rows: Vec<Vec<String>>,
    /// 行ごとの (ファイル名, そのファイルでの何件目。1 始まり)
    pub origins: Vec<(String, usize)>,
    pub files: Vec<String>,
    pub warnings: Vec<String>,
}

impl AuxTable {
    pub fn row_count(&self) -> usize {
        self.rows.len()
    }

    pub fn column_index(&self, name: &str) -> Option<usize> {
        find_column(&self.columns, name)
    }
}

/// folder 直下の補助 CSV（# があれば番号の順に全部）。大文字小文字は区別しない。
pub fn find_aux_files(folder: &Path, file_name: &str) -> Vec<std::path::PathBuf> {
    let file_name = py_strip(file_name);
    if file_name.is_empty() || check_aux_file_name(file_name).is_some() {
        return vec![];
    }
    if file_name.contains('#') {
        return discover_files(folder, file_name).into_iter().map(|e| e.path).collect();
    }
    let wanted = casefold(file_name);
    let Ok(read) = std::fs::read_dir(folder) else { return vec![] };
    for entry in read.filter_map(Result::ok) {
        let path = entry.path();
        if entry.file_name().to_str().is_some_and(|n| casefold(n) == wanted) && path.is_file() {
            return vec![path];
        }
    }
    vec![]
}

fn file_name_of(path: &Path) -> String {
    path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

/// 補助 CSV を読む。見つからなければ None。
///
/// 分割されたファイルの列名が違うときは、列名を合わせてつなげ（ない列は空欄）、警告を足す。
pub fn load_aux(folder: &Path, file_name: &str) -> Option<AuxTable> {
    let paths = find_aux_files(folder, file_name);
    if paths.is_empty() {
        return None;
    }
    let mut columns: Vec<String> = Vec::new();
    struct Part {
        name: String,
        names: Vec<String>,
        table: Table,
        positions: Vec<usize>,
    }
    let mut parts: Vec<Part> = Vec::new();
    let mut warnings = Vec::new();
    for path in &paths {
        let result = load_csv(path);
        let name = file_name_of(path);
        warnings.extend(result.warnings.iter().map(|w| format!("{name}: {w}")));
        if result.table.column_count() == 0 {
            continue; // 空のファイル
        }
        let names = result.table.columns.clone();
        let mut positions = Vec::with_capacity(names.len());
        for column in &names {
            // 列名は find_column と同じ決まり（完全一致）で合わせる
            let index = find_column(&columns, column).unwrap_or_else(|| {
                columns.push(column.clone());
                columns.len() - 1
            });
            positions.push(index);
        }
        parts.push(Part { name, names, table: result.table, positions });
    }
    if parts.len() > 1 && parts[1..].iter().any(|p| p.positions != parts[0].positions) {
        warnings.push("補助 CSV のファイルによって列名が違うため、列名を合わせてつなげました".into());
    }
    let mut rows = Vec::new();
    let mut origins = Vec::new();
    for part in &parts {
        for row in 0..part.table.row_count() {
            let mut merged = vec![String::new(); columns.len()];
            for (column, &position) in part.positions.iter().enumerate() {
                if merged[position].is_empty() {
                    // 同じ列名が重なったら最初の列（空欄なら次の列の値）
                    merged[position] = part.table.cell(row, column).to_owned();
                }
            }
            rows.push(merged);
            origins.push((part.name.clone(), row + 1));
        }
    }
    for part in &parts {
        if let Some(duplicate) = duplicate_name_warning(&part.names) {
            warnings.push(format!("{}: {duplicate}", part.name));
        }
    }
    Some(AuxTable { columns, rows, origins, files: paths.iter().map(|p| file_name_of(p)).collect(), warnings })
}

/// キーの比べ方の値。空欄以外がすべて数値として読めれば数値、そうでなければ文字列。
#[derive(Debug, Clone, Copy, PartialEq, PartialOrd)]
enum Key<'a> {
    Number(f64),
    Text(&'a str),
}

#[derive(Clone, Copy)]
struct KeyRule {
    numeric: bool,
}

impl KeyRule {
    fn new<'a>(keys: impl IntoIterator<Item = &'a str>) -> Self {
        let mut any = false;
        for key in keys {
            if is_blank(key) {
                continue;
            }
            any = true;
            if to_number(key).is_none() {
                return Self { numeric: false };
            }
        }
        Self { numeric: any }
    }

    fn key<'a>(&self, text: &'a str) -> Key<'a> {
        if self.numeric {
            Key::Number(to_number(text).unwrap_or(f64::NAN))
        } else {
            Key::Text(text)
        }
    }
}

fn cmp_keys(a: Key, b: Key) -> Ordering {
    a.partial_cmp(&b).unwrap_or(Ordering::Equal)
}

/// キーの中でいちばん大きいもの（空欄は除く。同じなら先のもの）。なければ None。
pub fn max_key<'a>(keys: &[&'a str]) -> Option<&'a str> {
    let rule = KeyRule::new(keys.iter().copied());
    let mut best: Option<&str> = None;
    for &key in keys.iter().filter(|k| !is_blank(k)) {
        if best.is_none_or(|b| cmp_keys(rule.key(key), rule.key(b)) == Ordering::Greater) {
            best = Some(key);
        }
    }
    best
}

/// メインの行（0 以上）と補助の行（!j）を、キーの順に差し込んだ並びを返す。
///
/// メインの行は並べ替えない。キーが空欄のメインの行は、差し込む位置の判断に使わない。
/// 差し込むのは、キーが after（前のファイルのいちばん大きいキー）より大きく、
/// このファイルのいちばん大きいキー以下の補助の行。前のファイルとのすき間の行はこのファイルの先頭に入る。
/// after が None（最初のファイル）なら下の端はなし。to_end（最後のファイル）なら上の端もなし。
/// 次のファイルの分と、キーが空欄の補助の行は差し込まない。
pub fn merge_order(main_keys: &[&str], aux_keys: &[&str], after: Option<&str>, to_end: bool) -> Vec<isize> {
    let rule = KeyRule::new(main_keys.iter().chain(aux_keys).copied().chain(after));
    let main_values: Vec<Key> = main_keys.iter().filter(|k| !is_blank(k)).map(|k| rule.key(k)).collect();
    let Some(high) = main_values.iter().copied().reduce(|a, b| if cmp_keys(b, a) == Ordering::Greater { b } else { a })
    else {
        return (0..main_keys.len() as isize).collect();
    };
    let low = after.map(|a| rule.key(a));
    let inside = |text: &str| {
        if is_blank(text) {
            return false;
        }
        let value = rule.key(text);
        low.is_none_or(|low| cmp_keys(value, low) == Ordering::Greater)
            && (to_end || cmp_keys(value, high) != Ordering::Greater)
    };
    let mut pending: Vec<usize> = (0..aux_keys.len()).filter(|&j| inside(aux_keys[j])).collect();
    pending.sort_by(|&a, &b| cmp_keys(rule.key(aux_keys[a]), rule.key(aux_keys[b]))); // 安定ソート
    let mut order = Vec::with_capacity(main_keys.len() + pending.len());
    let mut position = 0;
    for (i, main_key) in main_keys.iter().enumerate() {
        if !is_blank(main_key) {
            let value = rule.key(main_key);
            while position < pending.len() && cmp_keys(rule.key(aux_keys[pending[position]]), value) == Ordering::Less {
                order.push(!(pending[position] as isize));
                position += 1;
            }
        }
        order.push(i as isize);
    }
    order.extend(pending[position..].iter().map(|&j| !(j as isize))); // いちばん大きいキー以上の補助の行
    order
}

/// 補助 CSV をメインの表に差し込んだ見え方。
#[derive(Debug, Clone)]
pub struct AuxView {
    pub settings: AuxSettings,
    /// メインのキー列（元の列番号）
    pub main_key: usize,
    /// 補助のキー列
    pub aux_key: usize,
    /// 表示する補助の列（補助の列番号）
    pub shown: Vec<usize>,
    /// 差し込んだ行の並び（メインは 0 以上、補助は !j）
    pub order: Vec<isize>,
    /// 差し込めない理由（空なら差し込める）
    pub problem: String,
}

/// own（このファイルのキー列名）で探す。空欄なら相手のキー列名と同じ列、それもなければ 1 列目。
fn resolve_key(columns: &[String], own: &str, other: &str) -> Option<usize> {
    if !own.is_empty() {
        return find_column(columns, own);
    }
    if !other.is_empty() {
        if let Some(found) = find_column(columns, other) {
            return Some(found);
        }
    }
    Some(0)
}

/// メインのキー列の番号（build_aux_view と同じ決め方）。列がない・見つからなければ None。
pub fn main_key_column<G: Grid + ?Sized>(table: &G, settings: &AuxSettings) -> Option<usize> {
    if table.column_count() == 0 {
        return None;
    }
    resolve_key(table.columns(), &settings.main_key, &settings.aux_key)
}

/// after は前のタブのいちばん大きいキー（最初のタブなら None）、to_end は最後のタブなら true。
pub fn build_aux_view<G: Grid + ?Sized>(table: &G, aux: &AuxTable, settings: &AuxSettings, after: Option<&str>, to_end: bool) -> AuxView {
    let mut view = AuxView {
        settings: settings.clone(),
        main_key: 0,
        aux_key: 0,
        shown: vec![],
        order: vec![],
        problem: String::new(),
    };
    if table.column_count() == 0 {
        view.problem = "列がありません".into();
        return view;
    }
    if aux.columns.is_empty() {
        view.problem = "補助 CSV に列がありません".into();
        return view;
    }
    let Some(main_key) = resolve_key(table.columns(), &settings.main_key, &settings.aux_key) else {
        view.problem = format!("キー列 {} がありません", show_column_name(&settings.main_key));
        return view;
    };
    let Some(aux_key) = resolve_key(&aux.columns, &settings.aux_key, &settings.main_key) else {
        view.problem = format!("補助 CSV にキー列 {} がありません", show_column_name(&settings.aux_key));
        return view;
    };
    let hidden = find_columns(&aux.columns, settings.hidden_columns.iter().map(String::as_str));
    view.main_key = main_key;
    view.aux_key = aux_key;
    view.shown = (0..aux.columns.len()).filter(|j| *j != aux_key && !hidden.contains(j)).collect();
    let main_keys: Vec<&str> = (0..table.row_count()).map(|r| table.cell(r, main_key)).collect();
    let aux_keys: Vec<&str> = aux.rows.iter().map(|r| r[aux_key].as_str()).collect();
    view.order = merge_order(&main_keys, &aux_keys, after, to_end);
    view
}

#[cfg(test)]
mod tests {
    use super::*;

    const MAIN: &str = "time,no,label,speed,mode\n09:00,1,a,10,ON\n09:02,2,b,12,ON\n09:05,3,c,12,OFF\n";
    const AUX: &str = "time,event,level\n09:03,警報A,2\n09:01,操作B,1\n09:05,同時刻,3\n";

    fn m(main: &[&str], aux: &[&str], after: Option<&str>, to_end: bool) -> Vec<isize> {
        merge_order(main, aux, after, to_end)
    }

    #[test]
    fn merge_order_inserts_by_key_without_reordering_main() {
        assert_eq!(m(&["09:00", "09:02", "09:05"], &["09:03", "09:01", "09:05"], None, false), [0, !1, 1, !0, 2, !2]);
        assert_eq!(m(&["1", "2", "10"], &["9", "10"], None, false), [0, 1, !0, 2, !1]);
    }

    #[test]
    fn merge_order_takes_rows_after_previous_file_up_to_this_file() {
        let aux = ["0", "", "5", "11", "1", "10"];
        let main = ["1", "2", "10"];
        assert_eq!(m(&main, &aux, Some("0"), false), [0, !4, 1, !2, 2, !5]);
        assert_eq!(m(&main, &aux, Some("-5"), false), [!0, 0, !4, 1, !2, 2, !5]);
        assert_eq!(m(&main, &aux, None, false), [!0, 0, !4, 1, !2, 2, !5]);
        assert_eq!(m(&main, &aux, Some("1"), true), [0, 1, !2, 2, !5, !3]);
        assert_eq!(m(&[], &["x"], None, false), Vec::<isize>::new());
        assert_eq!(m(&["", "3"], &["3", "2"], Some("2"), false), [0, 1, !0]);
    }

    #[test]
    fn max_keys() {
        assert_eq!(max_key(&["9", "10", ""]), Some("10"));
        assert_eq!(max_key(&["09:05", "09:10"]), Some("09:10"));
        assert_eq!(max_key(&["", " "]), None);
    }

    #[test]
    fn merge_order_keeps_aux_order_for_equal_keys_and_unsorted_main() {
        assert_eq!(m(&["1", "5"], &["5", "5", "1"], None, false), [0, !2, 1, !0, !1]);
        assert_eq!(m(&["1", "9", "3", "10"], &["4"], None, false), [0, !0, 1, 2, 3]);
    }

    #[test]
    fn check_aux_file_names() {
        assert_eq!(check_aux_file_name(""), None);
        assert_eq!(check_aux_file_name("event.csv"), None);
        assert_eq!(check_aux_file_name("event_#.csv"), None);
        assert!(check_aux_file_name("sub/event.csv").unwrap().contains("使えない文字"));
        assert!(check_aux_file_name("e_#_#.csv").unwrap().contains("1 つだけ"));
    }

    #[test]
    fn load_single_and_numbered_files() {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path();
        std::fs::write(p.join("Event.CSV"), AUX).unwrap();
        let aux = load_aux(p, "event.csv").unwrap();
        assert_eq!(aux.columns, ["time", "event", "level"]);
        assert_eq!(aux.row_count(), 3);
        assert!(load_aux(p, "none.csv").is_none());

        std::fs::write(p.join("ev_2.csv"), "time,event\n09:10,b1\n").unwrap();
        std::fs::write(p.join("ev_1.csv"), "time,event\n09:00,a1\n09:01,a2\n").unwrap();
        let (sjis, _, _) = encoding_rs::SHIFT_JIS.encode("time,note,event\n09:20,メモ,c1\n");
        std::fs::write(p.join("ev_10.csv"), &sjis).unwrap();
        let aux = load_aux(p, "ev_#.csv").unwrap();
        assert_eq!(aux.files, ["ev_1.csv", "ev_2.csv", "ev_10.csv"]);
        assert_eq!(aux.columns, ["time", "event", "note"]);
        assert_eq!(
            aux.rows,
            [["09:00", "a1", ""], ["09:01", "a2", ""], ["09:10", "b1", ""], ["09:20", "c1", "メモ"]]
        );
        assert_eq!(aux.origins[2], ("ev_2.csv".to_string(), 1));
        assert!(aux.warnings.iter().any(|w| w.contains("列名が違う")));
    }

    fn main_table() -> Table {
        let rows: Vec<Vec<&str>> = MAIN.trim().split('\n').map(|l| l.split(',').collect()).collect();
        Table::from_rows(&rows, 5)
    }

    fn settings(main_key: &str, aux_key: &str) -> AuxSettings {
        AuxSettings { file_name: "aux.csv".into(), main_key: main_key.into(), aux_key: aux_key.into(), ..Default::default() }
    }

    #[test]
    fn key_name_falls_back_to_other_side_exactly() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join("aux.csv"), "event,time, TIME \n操作B,09:01,x\n警報A,09:03,y\n").unwrap();
        let data = main_table();
        let aux = load_aux(dir.path(), "aux.csv").unwrap();
        let view = |main: &str, aux_key: &str| build_aux_view(&data, &aux, &settings(main, aux_key), None, false);
        let v = view("time", "");
        assert_eq!((v.main_key, v.aux_key, v.problem.as_str()), (0, 1, ""));
        let v = view("", "time");
        assert_eq!((v.main_key, v.aux_key, v.problem.as_str()), (0, 1, ""));
        let v = view("label", "");
        assert_eq!((v.main_key, v.aux_key), (2, 0));
        let v = view("", "");
        assert_eq!((v.main_key, v.aux_key), (0, 0));
        let v = view("time", " TIME ");
        assert_eq!((v.main_key, v.aux_key, v.problem.as_str()), (0, 2, ""));
        assert_eq!(view("time", "TIME").problem, "補助 CSV にキー列 TIME がありません");
    }

    #[test]
    fn view_order_and_shown_columns() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join("aux.csv"), AUX).unwrap();
        let aux = load_aux(dir.path(), "aux.csv").unwrap();
        let mut s = settings("", "");
        s.hidden_columns = vec!["level".into()];
        let v = build_aux_view(&main_table(), &aux, &s, None, false);
        assert_eq!(v.shown, [1]);
        assert_eq!(v.order, [0, !1, 1, !0, 2, !2]);
    }
}
