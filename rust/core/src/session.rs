//! メインウィンドウの中身（画面に関係しない部分）。Python 版の MainWindow のうち、状態と決まり。
//!
//! 画面は操作ごとにここの関数を呼び、snapshot() で今の状態（タブ・ツールバー・ステータスなど）を受け取る。
//! 知らせ（ステータスバーに少し出す文）とメッセージの画面は snapshot() と一緒に渡す。

use std::collections::{BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::sync::{Arc, RwLock};

use serde::Serialize;

use crate::aux_csv::{build_aux_view, load_aux, main_key_column, max_key, AuxSettings, AuxTable};
use crate::coloring::ColorRule;
use crate::column_names::{CSourceSpec, ColumnNames, Entry};
use crate::column_sets::{find_by_name, matching_set, ColumnSet, MAX_SHORTCUT_SETS};
use crate::combined::CombinedTable;
use crate::loader::{delimiter_name, describe_file_pattern, DEFAULT_FILE_PATTERN, discover_files, format_count, load_csv, CsvFileEntry, LoadResult};
use crate::pattern_import::{load_pattern, pattern_rows, seconds_of_text, value_key_text, ImportedPattern, PatternSettings};
use crate::settings::AppSettings;
use crate::table::{duplicate_name_warning, show_column_name, Grid, FIXED_COLUMN_COUNT};
use crate::text::py_strip;
use crate::view::{color_key, ActiveAux, ColorCount, ColorFilter, Data, Excluded, TableView};

pub const APP_TITLE: &str = "CSVビュアー";

pub type SharedView = Arc<RwLock<TableView>>;

/// 表の鍵。表が替わるか中身が変わると変わる（画面はこれが変わったら覚えたセルを捨てる）。
pub fn view_key(view: &SharedView) -> String {
    format!("{:p}:{}", Arc::as_ptr(view), view.read().unwrap().version())
}

/// 列セットのツールチップなどに出す列の並び。
pub fn describe_columns(columns: &[String]) -> String {
    if columns.is_empty() {
        "（優先列なし）".into()
    } else {
        columns.join("、")
    }
}

pub fn placeholder_text(file_label: &str) -> String {
    format!(
        "「フォルダを開く…」（Ctrl+O）を押すか、\nフォルダをこのウィンドウにドラッグ＆ドロップしてください。\n\n\
         フォルダ直下の {file_label} を、番号順のタブで表示します。"
    )
}

/// ステータスバーに少しのあいだ出す文。
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Notice {
    pub text: String,
    pub ms: u32,
}

/// 待たせないメッセージの画面。
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Message {
    pub title: String,
    pub text: String,
    /// "info" か "warning"
    pub kind: &'static str,
}

struct Tab {
    entry: CsvFileEntry,
    result: Option<Arc<LoadResult>>,
    view: Option<SharedView>,
    filter_text: String,
    /// 色の絞り込み（列名フィルタと同じくタブごとに覚え、保存はしない）
    color_filter: ColorFilter,
    /// 手でつけた行の色（元の行番号 → 色）。メモリにだけ持ち、再読み込みで消える
    manual_colors: HashMap<usize, String>,
}

impl Tab {
    fn new(entry: CsvFileEntry) -> Self {
        Self {
            entry,
            result: None,
            view: None,
            filter_text: String::new(),
            color_filter: None,
            manual_colors: HashMap::new(),
        }
    }

    fn discard_data(&mut self) {
        self.result = None;
        self.view = None;
    }
}

/// 全部つなげて表示するために読むもの（読んでいないファイルは None）。
pub type CombineItems = Vec<(CsvFileEntry, Option<Arc<LoadResult>>)>;

/// つなげた表から表示を作るのに要るもの（裏の糸で作るため、先に写しておく）。
#[derive(Clone)]
pub struct ViewRecipe {
    names: Arc<ColumnNames>,
    priority: Vec<String>,
    only_priority: bool,
    rules: Vec<ColorRule>,
}

impl ViewRecipe {
    pub fn build(&self, data: Data) -> TableView {
        TableView::new(data, self.names.clone(), &self.priority, self.only_priority, &self.rules)
    }
}

pub struct Session {
    pub settings: AppSettings,
    names: Arc<ColumnNames>,
    folder: Option<PathBuf>,
    tabs: Vec<Tab>,
    tab_index: usize,
    /// 「変化した行だけ」「変化したセルを強調」「列セットの列だけ」「補助 CSV を差し込む」。起動時はいつもオフ
    pub change_filter_on: bool,
    pub change_highlight_on: bool,
    pub only_priority_on: bool,
    pub aux_on: bool,
    /// 「全部つなげて表示」。オン／オフは設定に覚える
    pub combined_on: bool,
    combined: Option<(Arc<CombinedTable>, SharedView)>,
    combined_filter_text: String,
    combined_color_filter: ColorFilter,
    combine_request: Option<CombineItems>,
    combining: bool,
    pattern: Option<ImportedPattern>,
    aux_table: Option<Arc<AuxTable>>,
    aux_loaded: bool,
    max_keys: HashMap<PathBuf, Option<String>>,
    last_row_color: Option<String>,
    placeholder: String,
    pattern_in_use: String,
    notices: Vec<Notice>,
    messages: Vec<Message>,
}

impl Session {
    pub fn new(settings: AppSettings) -> Self {
        let names = Arc::new(ColumnNames::new(settings.column_names().to_vec()));
        let combined_on = settings.values().combine_files;
        let pattern_in_use = settings.values().file_pattern.clone();
        let placeholder = placeholder_text(&describe_file_pattern(&pattern_in_use));
        let mut session = Self {
            settings,
            names,
            folder: None,
            tabs: vec![],
            tab_index: 0,
            change_filter_on: false,
            change_highlight_on: false,
            only_priority_on: false,
            aux_on: false,
            combined_on,
            combined: None,
            combined_filter_text: String::new(),
            combined_color_filter: None,
            combine_request: None,
            combining: false,
            pattern: None,
            aux_table: None,
            aux_loaded: false,
            max_keys: HashMap::new(),
            last_row_color: None,
            placeholder,
            pattern_in_use,
            notices: vec![],
            messages: vec![],
        };
        if !session.settings.problem.is_empty() {
            let problem = session.settings.problem.clone();
            session.notice(&problem, 15000);
            session.message("設定ファイル", &problem, "warning");
        }
        session
    }

    pub fn notice(&mut self, text: &str, ms: u32) {
        self.notices.push(Notice { text: text.replace('\n', " "), ms });
    }

    fn message(&mut self, title: &str, text: &str, kind: &'static str) {
        self.messages.push(Message { title: title.into(), text: text.into(), kind });
    }

    pub fn folder(&self) -> Option<&Path> {
        self.folder.as_deref()
    }

    pub fn file_label(&self) -> String {
        describe_file_pattern(&self.settings.values().file_pattern)
    }

    fn priority(&self) -> Vec<String> {
        self.settings.values().priority.clone()
    }

    pub fn names(&self) -> &ColumnNames {
        &self.names
    }

    /// メニューなどに出す列名。日本語名があれば「列名（日本語名）」。
    pub fn column_label(&self, name: &str) -> String {
        let japanese = self.names.lookup(name);
        if japanese.is_empty() {
            name.to_owned()
        } else {
            format!("{name}（{japanese}）")
        }
    }

    pub fn recipe(&self) -> ViewRecipe {
        ViewRecipe {
            names: self.names.clone(),
            priority: self.priority(),
            only_priority: self.only_priority_on,
            rules: self.settings.values().color_rules.clone(),
        }
    }

    // ---- 今の表 ----

    fn showing_combined(&self) -> bool {
        self.combined_on && self.combined.is_some()
    }

    /// 今表示している表（なければ None）。
    pub fn current_view(&self) -> Option<SharedView> {
        if self.combined_on {
            return self.combined.as_ref().map(|(_, v)| v.clone());
        }
        self.tabs.get(self.tab_index).and_then(|t| t.view.clone())
    }

    fn all_views(&self) -> Vec<SharedView> {
        let mut views: Vec<SharedView> = self.tabs.iter().filter_map(|t| t.view.clone()).collect();
        if let Some((_, view)) = &self.combined {
            views.push(view.clone());
        }
        views
    }

    fn current_filter_text(&self) -> String {
        if self.combined_on {
            return self.combined_filter_text.clone();
        }
        self.tabs.get(self.tab_index).map(|t| t.filter_text.clone()).unwrap_or_default()
    }

    // ---- フォルダ ----

    pub fn open_folder(&mut self, folder: &Path) {
        if !folder.is_dir() {
            self.notice(&format!("フォルダが見つかりません: {}", folder.display()), 5000);
            return;
        }
        self.combined = None;
        self.combining = false;
        self.combine_request = None;
        self.folder = Some(folder.to_owned());
        // 中止でその場はオフに戻っていても、覚えている設定がオンならまたつなげる。
        self.combined_on = self.settings.values().combine_files;
        self.forget_aux();
        self.settings.set_last_folder(&folder.display().to_string());
        let tabs = discover_files(folder, &self.settings.values().file_pattern).into_iter().map(Tab::new).collect();
        self.set_tabs(tabs, None);
        self.update_placeholder();
    }

    fn update_placeholder(&mut self) {
        let label = self.file_label();
        self.placeholder = match &self.folder {
            None => placeholder_text(&label),
            Some(folder) if self.tabs.is_empty() => {
                format!("{}\n\nこのフォルダの直下に {label} が見つかりませんでした。", folder.display())
            }
            Some(_) => String::new(),
        };
    }

    pub fn reload(&mut self) {
        let Some(folder) = self.folder.clone() else { return };
        if !folder.is_dir() {
            self.notice(&format!("フォルダが見つかりません: {}", folder.display()), 5000);
            return;
        }
        let current_number = self.tabs.get(self.tab_index).map(|t| t.entry.number);
        self.forget_aux();
        let mut old: HashMap<u128, Tab> = self.tabs.drain(..).map(|t| (t.entry.number, t)).collect();
        let mut tabs = vec![];
        for entry in discover_files(&folder, &self.settings.values().file_pattern) {
            let tab = match old.remove(&entry.number) {
                None => Tab::new(entry),
                Some(mut tab) => {
                    tab.entry = entry;
                    tab.discard_data();
                    tab.manual_colors.clear(); // 手でつけた色は再読み込みで消す
                    tab
                }
            };
            tabs.push(tab);
        }
        let count = tabs.len();
        self.set_tabs(tabs, current_number);
        self.update_placeholder();
        self.notice(&format!("再読み込みしました（{count} ファイル）"), 4000);
    }

    fn set_tabs(&mut self, tabs: Vec<Tab>, preferred_number: Option<u128>) {
        self.tabs = tabs;
        self.tab_index = self.tabs.iter().position(|t| Some(t.entry.number) == preferred_number).unwrap_or(0);
        if self.combined_on {
            // 全部つなげて表示中は、読み直してつなげ直す（終わるまで表は空）。
            self.combined = None;
            if self.tabs.is_empty() {
                self.combine_failed("");
            } else {
                self.start_combine();
            }
            return;
        }
        self.show_current();
    }

    // ---- タブ ----

    pub fn tab_count(&self) -> usize {
        self.tabs.len()
    }

    pub fn tab_index(&self) -> usize {
        self.tab_index
    }

    pub fn select_tab(&mut self, index: usize) {
        if index < self.tabs.len() && !self.combined_on {
            self.tab_index = index;
            self.show_current();
        }
    }

    /// 次・前のタブへ。全部つなげて表示中は、次・前のファイルの先頭の行へ（移る表示上の行を返す）。
    /// row は今のセルの行（なければいちばん上に見えている行）。
    pub fn step_tab(&mut self, step: isize, row: usize) -> Option<usize> {
        if self.combined_on {
            return self.step_file(step, row);
        }
        let count = self.tabs.len();
        if count > 0 {
            self.select_tab((self.tab_index as isize + step).rem_euclid(count as isize) as usize);
        }
        None
    }

    /// 番号のタブへ（つなげた表なら、そのファイルの先頭の行を返す）。
    pub fn jump_to_number(&mut self, text: &str) -> Option<usize> {
        let text = text.trim();
        if text.is_empty() || !text.chars().all(|c| c.is_ascii_digit()) {
            return None;
        }
        let Ok(number) = text.parse::<u128>() else { return None };
        if self.combined_on {
            return self.jump_to_file(number);
        }
        match self.tabs.iter().position(|t| t.entry.number == number) {
            Some(index) => self.select_tab(index),
            None => self.notice(&format!("番号 {number} のファイルはありません"), 4000),
        }
        None
    }

    fn show_current(&mut self) {
        if self.combined_on {
            if let Some((_, view)) = self.combined.clone() {
                let filter = self.combined_filter_text.clone();
                let colors = self.combined_color_filter.clone();
                self.sync_view(&view, &filter, &colors, None);
            }
            return;
        }
        let index = self.tab_index;
        if index >= self.tabs.len() {
            return;
        }
        self.ensure_view(index);
        let view = self.tabs[index].view.clone().expect("ensure_view で作った");
        let filter = self.tabs[index].filter_text.clone();
        let colors = self.tabs[index].color_filter.clone();
        self.sync_view(&view, &filter, &colors, Some(index));
    }

    fn ensure_view(&mut self, index: usize) {
        if self.tabs[index].view.is_some() {
            return;
        }
        let result = match &self.tabs[index].result {
            Some(r) => r.clone(),
            None => {
                let r = Arc::new(load_csv(&self.tabs[index].entry.path));
                self.tabs[index].result = Some(r.clone());
                r
            }
        };
        let mut view = self.recipe().build(Data::Single(result));
        view.set_manual_colors(self.tabs[index].manual_colors.clone());
        self.apply_pattern(&mut view);
        self.tabs[index].view = Some(Arc::new(RwLock::new(view)));
    }

    /// 表の列と行の選び方を、今の列名フィルタ・変化フィルタ・補助 CSV に合わせる。
    fn sync_view(&mut self, view: &SharedView, filter_text: &str, colors: &ColorFilter, tab: Option<usize>) {
        let excluded = self.change_excluded();
        let highlight = self.highlight_excluded();
        let aux_changed = !self.aux_matches(&view.read().unwrap());
        let aux = if aux_changed { Some(self.aux_view_for(view, tab)) } else { None };
        let mut v = view.write().unwrap();
        if v.filter_text != filter_text || v.change_excluded != excluded || v.highlight_excluded != highlight {
            v.set_view(filter_text, excluded, highlight);
        }
        if let Some(aux) = aux {
            v.set_aux(aux);
        }
        v.set_color_filter(colors.clone()); // 同じなら何もしない
    }

    // ---- 色の絞り込み ----

    /// 残す色を決める（None で絞り込みをやめる。"" は色のない行）。
    pub fn set_color_filter(&mut self, colors: Option<Vec<String>>) {
        let filter: ColorFilter = colors.map(|colors| {
            colors.iter().map(|c| if c.trim().is_empty() { String::new() } else { color_key(c) }).collect()
        });
        if self.combined_on {
            if self.combined.is_none() {
                return;
            }
            self.combined_color_filter = filter;
        } else if let Some(tab) = self.tabs.get_mut(self.tab_index) {
            tab.color_filter = filter;
        } else {
            return;
        }
        self.show_current();
    }

    /// 表示上の行 view_rows の色（色のない行は ""）の行だけにする（右クリックの「この色の行だけ表示」）。
    pub fn color_filter_from_rows(&mut self, view_rows: &[usize]) {
        let colors = match self.current_view() {
            Some(view) => {
                let v = view.read().unwrap();
                let colors: BTreeSet<String> = view_rows
                    .iter()
                    .filter(|&&r| r < v.row_count() && !v.is_aux_row(r))
                    .map(|&r| v.row_color(r).map(color_key).unwrap_or_default())
                    .collect();
                colors
            }
            None => return,
        };
        if colors.is_empty() {
            return;
        }
        self.set_color_filter(Some(colors.into_iter().collect()));
    }

    // ---- 列名フィルタ・変化フィルタ ----

    pub fn set_filter_text(&mut self, text: &str) {
        if self.combined_on {
            if self.combined.is_none() {
                return;
            }
            self.combined_filter_text = text.to_owned();
        } else if let Some(tab) = self.tabs.get_mut(self.tab_index) {
            tab.filter_text = text.to_owned();
        } else {
            return;
        }
        self.show_current();
    }

    fn active_excluded(&self) -> BTreeSet<String> {
        let values = self.settings.values();
        find_by_name(&values.exclude_sets, &values.active_exclude_set)
            .map(|i| values.exclude_sets[i].columns.iter().cloned().collect())
            .unwrap_or_default()
    }

    fn change_excluded(&self) -> Excluded {
        self.change_filter_on.then(|| self.active_excluded())
    }

    fn highlight_excluded(&self) -> Excluded {
        self.change_highlight_on.then(|| self.active_excluded())
    }

    pub fn set_change_filter(&mut self, on: bool) {
        if on != self.change_filter_on {
            self.change_filter_on = on;
            self.show_current();
        }
    }

    pub fn set_change_highlight(&mut self, on: bool) {
        if on != self.change_highlight_on {
            self.change_highlight_on = on;
            self.show_current();
        }
    }

    pub fn set_active_exclude_set(&mut self, name: &str) {
        self.settings.set_active_exclude_set(name);
        self.show_current();
    }

    /// 除外リストの画面で決めたものを保存して使う。
    pub fn set_exclude_sets(&mut self, sets: &[ColumnSet], active: &str) {
        self.settings.set_exclude_sets(sets);
        self.set_active_exclude_set(active);
    }

    /// 除外リストの画面に出す、今の表の列ごとの変化の割合（固定列を除く。表がなければ空）。
    pub fn change_rates(&self) -> Vec<(String, f64)> {
        let Some(view) = self.current_view() else { return vec![] };
        let view = view.read().unwrap();
        let columns = view.data().columns().to_vec();
        let rates = view.change_rates();
        columns.into_iter().zip(rates).skip(FIXED_COLUMN_COUNT).collect()
    }

    // ---- 優先列・列セット ----

    pub fn set_priority(&mut self, names: &[String]) {
        self.settings.set_priority(names);
        if names.is_empty() {
            self.only_priority_on = false; // 優先列がなければ「列セットの列だけ」はオフ
        }
        self.apply_columns();
    }

    fn apply_columns(&mut self) {
        let names = self.priority();
        for view in self.all_views() {
            view.write().unwrap().set_priority(&names, self.only_priority_on);
        }
    }

    pub fn set_only_priority(&mut self, on: bool) {
        let on = on && !self.priority().is_empty();
        if on != self.only_priority_on {
            self.only_priority_on = on;
            self.apply_columns();
        }
    }

    /// 列見出しの右クリック: 表示上の列を優先列の最後に足すか、優先列なら外す（固定列・補助の列はそのまま）。
    pub fn toggle_priority(&mut self, view_column: usize) {
        let Some(view) = self.current_view() else { return };
        let (source, name) = {
            let v = view.read().unwrap();
            if view_column >= v.column_count() {
                return;
            }
            (v.source_column(view_column), v.column_name(view_column).to_owned())
        };
        if source < FIXED_COLUMN_COUNT as isize {
            return;
        }
        let mut priority = self.priority();
        if priority.contains(&name) {
            priority.retain(|n| n != &name);
        } else {
            priority.push(name);
        }
        self.set_priority(&priority);
    }

    /// 列見出しの右クリックのメニュー。
    pub fn header_menu(&self, view_column: usize) -> Vec<MenuEntry> {
        let Some(view) = self.current_view() else { return vec![] };
        let v = view.read().unwrap();
        if view_column >= v.column_count() {
            return vec![];
        }
        let source = v.source_column(view_column);
        let name = v.column_name(view_column);
        let label = self.column_label(name);
        let priority = self.priority();
        let mut menu = vec![];
        if source < 0 {
            menu.push(MenuEntry::disabled(&format!("「{label}」は補助 CSV の列です")));
        } else if (source as usize) < FIXED_COLUMN_COUNT {
            menu.push(MenuEntry::disabled(&format!("「{label}」は固定列です")));
        } else if priority.iter().any(|n| n == name) {
            menu.push(MenuEntry::item("ctx_priority_toggle", &format!("「{label}」の優先表示を解除")));
        } else {
            menu.push(MenuEntry::item("ctx_priority_toggle", &format!("「{label}」を左へ優先表示")));
        }
        if !priority.is_empty() {
            menu.push(MenuEntry::item("ctx_priority_none", "優先列をすべて解除"));
        }
        menu.push(MenuEntry::Separator);
        menu.push(MenuEntry::item("edit_columns", "列の並び…"));
        menu
    }

    /// セルの右クリックのメニュー。rows は色をつける表示上の行、on_cell はセルの上で押したか。
    pub fn cell_menu(&self, rows: &[usize], on_cell: bool, has_selection: bool) -> Vec<MenuEntry> {
        let mut menu = vec![
            MenuEntry::Item { id: "ctx_copy_cell".into(), text: "このセルをコピー".into(), enabled: on_cell },
            MenuEntry::Item {
                id: "ctx_copy_selection".into(),
                text: "選択範囲をコピー\tCtrl+C".into(),
                enabled: has_selection,
            },
        ];
        let Some(view) = self.current_view().filter(|_| on_cell) else { return menu };
        let v = view.read().unwrap();
        menu.push(MenuEntry::Separator);
        let rows: Vec<usize> = rows.iter().copied().filter(|&r| r < v.row_count() && !v.is_aux_row(r)).collect();
        if rows.is_empty() {
            menu.push(MenuEntry::disabled("補助 CSV の行には色をつけられません"));
            return menu;
        }
        let target = if rows.len() > 1 { format!("{} 行", rows.len()) } else { "この行".into() };
        if self.last_row_color.is_some() {
            // 画面は前回の色の見本を付けて出す
            menu.push(MenuEntry::item("ctx_color_last", &format!("{target}を前回の色で塗る")));
        }
        menu.push(MenuEntry::item("ctx_color_choose", &format!("{target}に色をつける…")));
        let has_manual = rows.iter().any(|&r| v.manual_colors().contains_key(&(v.source_row(r) as usize)));
        menu.push(MenuEntry::Item {
            id: "ctx_color_remove".into(),
            text: format!("{target}の手動の色を外す"),
            enabled: has_manual,
        });
        menu.push(MenuEntry::Item {
            id: "clear_colors".into(),
            text: "このタブの手動の色をすべて外す".into(),
            enabled: !v.manual_colors().is_empty(),
        });
        menu.push(MenuEntry::Separator);
        let colors: BTreeSet<String> = rows.iter().map(|&r| v.row_color(r).map(color_key).unwrap_or_default()).collect();
        let text = match (colors.len(), colors.first().map(String::as_str)) {
            (1, Some("")) => format!("{target}と同じく色のない行だけ表示"),
            (1, _) => format!("{target}と同じ色の行だけ表示"),
            (n, _) => format!("{target}の色（{n} 種類）の行だけ表示"),
        };
        menu.push(MenuEntry::item("ctx_color_only", &text));
        if v.color_filter().is_some() {
            menu.push(MenuEntry::item("ctx_color_all", "色の絞り込みをやめる"));
        }
        menu
    }

    pub fn clear_priority(&mut self) {
        self.set_priority(&[]);
        self.notice("優先列を外しました", 3000);
    }

    pub fn apply_column_set(&mut self, index: usize) {
        let sets = self.settings.values().column_sets.clone();
        let Some(column_set) = sets.get(index) else {
            self.notice(&format!("{} 番目の列セットはありません", index + 1), 3000);
            return;
        };
        self.set_priority(&column_set.columns);
        let missing: Vec<String> = match self.current_view() {
            Some(view) => {
                let view = view.read().unwrap();
                let columns = view.data().columns();
                column_set.columns.iter().filter(|c| !columns.contains(c)).cloned().collect()
            }
            None => vec![],
        };
        let mut text = format!("列セット「{}」に切り替えました", column_set.name);
        if !missing.is_empty() {
            text += &format!("（このファイルにない列は無視: {}）", missing.join("、"));
        }
        self.notice(&text, 5000);
    }

    /// 「今の並びを列セットに保存」で最初に出す名前（今の並びと同じセットがあればその名前）。
    pub fn default_set_name(&self) -> String {
        let sets = &self.settings.values().column_sets;
        match matching_set(sets, &self.priority()) {
            Some(i) => sets[i].name.clone(),
            None => format!("セット{}", sets.len() + 1),
        }
    }

    /// 同じ名前で中身の違う列セットがあれば true（上書きしてよいか聞く）。
    pub fn set_name_conflicts(&self, name: &str) -> bool {
        let sets = &self.settings.values().column_sets;
        find_by_name(sets, name.trim()).is_some_and(|i| sets[i].columns != self.priority())
    }

    /// 今の優先列を列セットとして保存する（同じ名前があれば上書き）。
    pub fn save_column_set(&mut self, name: &str) {
        let name = name.trim();
        let priority = self.priority();
        if name.is_empty() || priority.is_empty() {
            return;
        }
        let mut sets = self.settings.values().column_sets.clone();
        let index = match find_by_name(&sets, name) {
            Some(i) => {
                sets[i].columns = priority;
                i
            }
            None => {
                sets.push(ColumnSet { name: name.to_owned(), columns: priority });
                sets.len() - 1
            }
        };
        self.settings.set_column_sets(&sets);
        let key = if index < MAX_SHORTCUT_SETS { format!("（Ctrl+{}）", index + 1) } else { String::new() };
        self.notice(&format!("列セット「{name}」を保存しました{key}"), 4000);
    }

    pub fn set_column_sets(&mut self, sets: &[ColumnSet]) {
        self.settings.set_column_sets(sets);
    }

    /// 今の表の列名（列の並びの画面で使う。固定列と残りに分ける）。
    pub fn current_columns(&self) -> Vec<String> {
        self.current_view().map(|v| v.read().unwrap().data().columns().to_vec()).unwrap_or_default()
    }

    // ---- 行の色 ----

    /// 表示上の行に色をつける（None で外す）。補助の行には色をつけない。
    pub fn color_rows(&mut self, view_rows: &[usize], color: Option<&str>) {
        let Some(view) = self.current_view() else { return };
        let sources: Vec<usize> = {
            let v = view.read().unwrap();
            view_rows.iter().filter(|&&r| r < v.row_count()).map(|&r| v.source_row(r)).filter(|&s| s >= 0).map(|s| s as usize).collect()
        };
        if let Some((table, _)) = self.combined.clone().filter(|_| self.combined_on) {
            // つなげた表の色は、ファイルごとのタブの色に書く
            for source in sources {
                let (part, local) = table.locate(source);
                let path = &table.parts[part].entry.path;
                if let Some(tab) = self.tabs.iter_mut().find(|t| &t.entry.path == path) {
                    set_color(&mut tab.manual_colors, local, color);
                    if let Some(tab_view) = &tab.view {
                        tab_view.write().unwrap().set_manual_colors(tab.manual_colors.clone());
                    }
                }
            }
            let colors = self.combined_colors(&table);
            view.write().unwrap().set_manual_colors(colors);
        } else if let Some(tab) = self.tabs.get_mut(self.tab_index) {
            for source in sources {
                set_color(&mut tab.manual_colors, source, color);
            }
            view.write().unwrap().set_manual_colors(tab.manual_colors.clone());
        }
        if let Some(color) = color {
            self.last_row_color = Some(color.to_owned());
        }
    }

    /// つなげた表の手でつけた色（ファイルごとのタブの色を、つなげた表の行番号にずらしたもの）。
    fn combined_colors(&self, table: &CombinedTable) -> HashMap<usize, String> {
        let mut colors = HashMap::new();
        for part in &table.parts {
            if let Some(tab) = self.tabs.iter().find(|t| t.entry.path == part.entry.path) {
                colors.extend(tab.manual_colors.iter().map(|(row, c)| (part.start + row, c.clone())));
            }
        }
        colors
    }

    pub fn clear_manual_colors(&mut self) {
        let Some(view) = self.current_view() else { return };
        let rows: Vec<usize> = {
            let v = view.read().unwrap();
            (0..v.row_count()).collect()
        };
        if self.showing_combined() {
            self.color_rows(&rows, None);
        } else if let Some(tab) = self.tabs.get_mut(self.tab_index) {
            tab.manual_colors.clear();
            view.write().unwrap().set_manual_colors(HashMap::new());
        }
    }

    pub fn last_row_color(&self) -> Option<&str> {
        self.last_row_color.as_deref()
    }

    pub fn set_color_rules(&mut self, rules: &[ColorRule]) {
        self.settings.set_color_rules(rules);
        for view in self.all_views() {
            view.write().unwrap().set_rules(rules);
        }
    }

    pub fn set_column_names(&mut self, entries: Vec<Entry>) {
        self.names = Arc::new(ColumnNames::new(entries.clone()));
        self.settings.set_column_names(entries);
        for view in self.all_views() {
            view.write().unwrap().set_names(self.names.clone());
        }
    }

    // ---- 補助 CSV ----

    fn forget_aux(&mut self) {
        self.aux_table = None;
        self.aux_loaded = false;
        self.max_keys.clear();
    }

    fn ensure_aux(&mut self) -> Option<Arc<AuxTable>> {
        if !self.aux_loaded {
            if let Some(folder) = &self.folder {
                let file_name = self.settings.values().aux.file_name.clone();
                self.aux_table = if file_name.is_empty() { None } else { load_aux(folder, &file_name).map(Arc::new) };
                self.aux_loaded = true;
            }
        }
        self.aux_table.clone()
    }

    /// 設定画面に出す補助 CSV の列名（今のフォルダに補助 CSV がなければ None）。
    pub fn aux_columns_for_settings(&mut self) -> Option<Vec<String>> {
        if self.folder.is_none() || self.settings.values().aux.file_name.is_empty() {
            return None;
        }
        self.ensure_aux().map(|a| a.columns.clone())
    }

    fn aux_matches(&self, view: &TableView) -> bool {
        if !self.aux_on {
            return view.aux().is_none();
        }
        if self.aux_loaded && self.aux_table.is_none() {
            return view.aux().is_none(); // 補助 CSV が見つからない
        }
        match (view.aux(), &self.aux_table) {
            (Some(aux), Some(table)) => {
                self.aux_loaded && Arc::ptr_eq(&aux.table, table) && aux.view.settings == self.settings.values().aux
            }
            _ => false,
        }
    }

    fn aux_view_for(&mut self, view: &SharedView, tab: Option<usize>) -> Option<ActiveAux> {
        if !self.aux_on {
            return None;
        }
        let aux = self.ensure_aux()?;
        let settings = self.settings.values().aux.clone();
        let (after, to_end) = match tab {
            None => (None, true), // つなげた表にはタブに分けずに全部の行を差し込む
            Some(index) => (self.previous_max_key(index), index + 1 == self.tabs.len()),
        };
        let v = view.read().unwrap();
        let aux_view = build_aux_view(v.data(), &aux, &settings, after.as_deref(), to_end);
        Some(ActiveAux { table: aux, view: aux_view })
    }

    /// 前のタブのいちばん大きいキー。キーがないタブは飛ばしてさらに前を見る。最初のタブなら None。
    fn previous_max_key(&mut self, index: usize) -> Option<String> {
        (0..index).rev().find_map(|i| self.max_key_of(i))
    }

    /// そのタブのメインのキーのいちばん大きい値。読んでいないファイルは読むが、値だけ覚える。
    fn max_key_of(&mut self, index: usize) -> Option<String> {
        let path = self.tabs[index].entry.path.clone();
        if let Some(found) = self.max_keys.get(&path) {
            return found.clone();
        }
        let result = self.tabs[index].result.clone().unwrap_or_else(|| Arc::new(load_csv(&path)));
        let table = &result.table;
        let found = main_key_column(table, &self.settings.values().aux).and_then(|column| {
            let keys: Vec<&str> = (0..table.row_count()).map(|r| table.cell(r, column)).collect();
            max_key(&keys).map(str::to_owned)
        });
        self.max_keys.insert(path, found.clone());
        found
    }

    pub fn aux_enabled(&self) -> bool {
        !self.settings.values().aux.file_name.is_empty()
    }

    pub fn aux_tip(&self) -> String {
        let file_name = &self.settings.values().aux.file_name;
        if file_name.is_empty() {
            "補助 CSV のファイル名を「設定…」の「補助 CSV」タブで決めると使えます (Ctrl+R)".into()
        } else {
            format!("開いたフォルダの {} の行を、キーの順にメインの表の間に差し込む (Ctrl+R)", file_name.replace('#', "数字"))
        }
    }

    /// 補助 CSV の差し込みのオン／オフ。ファイル名を決めていなければオンにしない。
    pub fn set_aux_insert(&mut self, on: bool) {
        let on = on && self.aux_enabled();
        if on != self.aux_on {
            self.aux_on = on;
            self.show_current();
        }
    }

    pub fn set_aux_settings(&mut self, value: &AuxSettings) {
        self.settings.set_aux_settings(value);
        self.forget_aux();
        self.apply_pattern_all(); // 試験パターンの時刻の列は、空欄なら補助 CSV のキー列と同じ
        if value.file_name.is_empty() {
            self.aux_on = false;
        }
        self.show_current();
    }

    fn aux_status(&self, view: &TableView) -> String {
        if !self.aux_on {
            return String::new();
        }
        let file_name = self.settings.values().aux.file_name.replace('#', "数字");
        let Some(table) = &self.aux_table else {
            return format!("差し込みなし: {file_name} が見つかりません");
        };
        let Some(aux) = view.aux() else { return String::new() };
        if !aux.view.problem.is_empty() {
            return format!("差し込みなし: {}", aux.view.problem);
        }
        let main_name = show_column_name(&view.data().columns()[aux.view.main_key]);
        let aux_name = show_column_name(&aux.table.columns[aux.view.aux_key]);
        let mut text =
            format!("補助 {} 行を差し込み（キー: {main_name} ← {aux_name}）", format_count(view.aux_row_count()));
        if !table.warnings.is_empty() {
            text += &format!("（⚠ {}）", table.warnings.join("／"));
        }
        text
    }

    // ---- 試験パターン ----

    /// xlsm を読み、列を優先列にして（列セットには足さない）、時刻の行に色をつける。
    pub fn import_test_pattern(&mut self, path: &Path) -> bool {
        let settings = self.settings.values().pattern.clone();
        let pattern = match load_pattern(path, &settings) {
            Ok(p) => p,
            Err(error) => {
                self.message("試験パターン取り込み", &error, "warning");
                return false;
            }
        };
        let file_name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        let mut text = format!(
            "試験パターン {file_name} を取り込みました: 列 {} 個・時刻 {} 個",
            format_count(pattern.columns.len()),
            format_count(pattern.times.len())
        );
        if self.folder.is_none() {
            text += "（フォルダを開くと色をつけます）";
        }
        let special = pattern.special_summary(&settings);
        if !special.is_empty() {
            text += &format!("   {}", special.join("／"));
        }
        let warnings = pattern.warnings.clone();
        let columns = pattern.columns.clone();
        self.pattern = Some(pattern);
        self.set_priority(&columns); // 一時的な列セット（ツールバーは「未保存の並び」）
        self.apply_pattern_all();
        self.notice(&text, 15000);
        if !warnings.is_empty() {
            let shown: Vec<&str> = warnings.iter().take(20).map(String::as_str).collect();
            self.message(
                "試験パターン取り込み",
                &format!("取り込みましたが、読めなかったセルがあります。\n\n{}", shown.join("\n")),
                "info",
            );
        }
        true
    }

    pub fn clear_test_pattern(&mut self) {
        self.pattern = None;
        self.apply_pattern_all();
        self.notice("試験パターンの色を外しました", 3000);
    }

    pub fn has_pattern(&self) -> bool {
        self.pattern.is_some()
    }

    pub fn set_pattern_settings(&mut self, value: &PatternSettings) {
        self.settings.set_pattern_settings(value);
        self.apply_pattern_all();
    }

    /// 試験パターンと比べる時刻の列。設定が空欄なら補助 CSV のキー列と同じ列。
    fn pattern_time_column(&self, data: &Data) -> Option<usize> {
        let name = &self.settings.values().pattern.time_column;
        if !name.is_empty() {
            return data.column_index(name);
        }
        main_key_column(data, &self.settings.values().aux)
    }

    fn apply_pattern(&self, view: &mut TableView) {
        let Some(pattern) = &self.pattern else {
            if !view.pattern_rows().is_empty() {
                view.set_pattern(HashMap::new());
            }
            return;
        };
        let times = pattern_rows(view.data(), self.pattern_time_column(view.data()), &pattern.time_set());
        let colors = pattern.time_colors(&self.settings.values().pattern);
        view.set_pattern(times.into_iter().map(|(row, time)| (row, colors[&time].clone())).collect());
    }

    pub fn apply_pattern_all(&mut self) {
        for view in self.all_views() {
            self.apply_pattern(&mut view.write().unwrap());
        }
    }

    fn pattern_status(&self, view: &TableView) -> String {
        let Some(pattern) = &self.pattern else { return String::new() };
        let Some(column) = self.pattern_time_column(view.data()) else {
            let name = &self.settings.values().pattern.time_column;
            return format!("試験パターン: 時刻の列 {} がありません", show_column_name(name));
        };
        let matched: BTreeSet<Option<u32>> =
            view.pattern_rows().keys().map(|&row| seconds_of_text(view.data().cell(row, column))).collect();
        format!(
            "試験パターン: 時刻 {} / {} 個が当てはまる",
            format_count(matched.len()),
            format_count(pattern.time_set().len())
        )
    }

    // ---- 全部つなげて表示 ----

    pub fn combined_enabled(&self) -> bool {
        // フォルダを開く前でもオンにしておける（開いたときにつなげる）。
        self.combined_on || !self.tabs.is_empty() || self.folder.is_none()
    }

    /// 全ファイルを 1 つの表にする（オン）か、ファイルごとのタブに戻す（オフ）。
    pub fn set_combined(&mut self, on: bool) {
        let on = on && (!self.tabs.is_empty() || self.folder.is_none());
        if on == self.combined_on {
            return;
        }
        self.combined_on = on;
        self.settings.set_combine_files(on); // 自分で切り替えたときだけ覚える（中止では変えない）
        if self.folder.is_none() {
            return; // まだフォルダを開いていなければ、覚えるだけ
        }
        if on {
            self.start_combine();
        } else {
            self.leave_combined();
        }
    }

    fn start_combine(&mut self) {
        self.combining = true;
        self.combine_request = Some(self.tabs.iter().map(|t| (t.entry.clone(), t.result.clone())).collect());
    }

    /// 裏で読んでつなげるもの（あれば）。画面はこれを受け取ったら load_and_combine を裏の糸で動かす。
    pub fn take_combine_request(&mut self) -> Option<CombineItems> {
        self.combine_request.take()
    }

    pub fn combining(&self) -> bool {
        self.combining
    }

    /// つなげ終わった（中止なら None）。
    pub fn finish_combine(&mut self, done: Option<(Arc<CombinedTable>, TableView)>) {
        if !self.combining {
            return; // 止めた読み込み
        }
        self.combining = false;
        if !self.combined_on {
            return;
        }
        let Some((table, mut view)) = done else {
            self.combine_failed(""); // 中止
            return;
        };
        // 読んだ結果はタブにも渡す（タブに戻ったときに読み直さない）
        for part in &table.parts {
            if let Some(tab) = self.tabs.iter_mut().find(|t| t.entry.path == part.entry.path) {
                if tab.result.is_none() {
                    tab.result = Some(part.result.clone());
                }
            }
        }
        view.set_manual_colors(self.combined_colors(&table));
        self.apply_pattern(&mut view);
        let priority = self.priority();
        view.set_priority(&priority, self.only_priority_on);
        self.combined = Some((table, Arc::new(RwLock::new(view))));
        self.show_current();
    }

    /// つなげられなかった・中止した。オフに戻し、ファイルごとのタブに戻る。
    fn combine_failed(&mut self, text: &str) {
        self.combined_on = false;
        self.leave_combined();
        if !text.is_empty() {
            self.notice(text, 10000);
            self.message("全部つなげて表示", text, "info");
        }
    }

    /// 読み込み中に中止した。
    pub fn cancel_combine(&mut self) {
        if self.combining {
            self.finish_combine(None);
        }
    }

    fn leave_combined(&mut self) {
        self.combined = None;
        self.combining = false;
        self.combine_request = None;
        self.show_current();
    }

    /// つなげた表で、今の行（なければ見えている先頭の行）がどのファイルか。
    fn current_part(&self, row: usize) -> Option<usize> {
        let (table, view) = self.combined.as_ref()?;
        let view = view.read().unwrap();
        // 補助の行なら、その下のメインの行で決める
        let source = (row..view.row_count()).map(|r| view.source_row(r)).find(|&s| s >= 0);
        Some(source.map_or(table.parts.len().saturating_sub(1), |s| table.part_index(s as usize)))
    }

    fn go_to_part(&self, index: usize) -> Option<usize> {
        let (table, view) = self.combined.as_ref()?;
        let start = table.parts[index].start;
        view.read().unwrap().first_view_row_from(start)
    }

    fn step_file(&mut self, step: isize, row: usize) -> Option<usize> {
        let count = self.combined.as_ref()?.0.parts.len();
        if count == 0 {
            return None;
        }
        let part = self.current_part(row)?;
        self.go_to_part((part as isize + step).rem_euclid(count as isize) as usize)
    }

    fn jump_to_file(&mut self, number: u128) -> Option<usize> {
        let index = self.combined.as_ref()?.0.parts.iter().position(|p| p.entry.number == number);
        let Some(index) = index else {
            self.notice(&format!("番号 {number} のファイルはありません"), 4000);
            return None;
        };
        let row = self.go_to_part(index);
        if row.is_none() {
            self.notice(&format!("番号 {number} のファイルの行は表示されていません"), 4000);
        }
        row
    }

    /// 全部つなげた表で、表示上の行 row がどのファイルの何行目か（ステータスバーの右に出す）。
    pub fn location(&self, row: usize) -> String {
        let Some((table, view)) = self.combined.as_ref().filter(|_| self.combined_on) else { return String::new() };
        let view = view.read().unwrap();
        if row >= view.row_count() {
            return String::new();
        }
        let source = view.source_row(row);
        if source < 0 {
            return "補助 CSV の行".into();
        }
        let (part, local) = table.locate(source as usize);
        let name = table.parts[part].entry.path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        format!("{name} の {} 行目", format_count(local + 1))
    }

    // ---- 設定 ----

    pub fn set_file_pattern(&mut self, pattern: &str) {
        self.settings.set_file_pattern(pattern);
        self.pattern_in_use = self.settings.values().file_pattern.clone();
        if self.folder.is_none() {
            self.update_placeholder();
        } else {
            self.reload();
        }
    }

    /// 設定ファイルを読み直して画面に反映する。
    pub fn reload_settings_file(&mut self) {
        self.settings.reload();
        self.apply_settings_from_file();
        if self.settings.problem.is_empty() {
            self.notice("設定ファイルを読み直しました", 4000);
        } else {
            let problem = self.settings.problem.clone();
            self.notice(&problem, 15000);
            self.message("設定ファイル", &problem, "warning");
        }
    }

    /// 読み直した設定を反映する（外で直した設定ファイルを読んだあと）。
    pub fn apply_settings_from_file(&mut self) {
        let rules = self.settings.values().color_rules.clone();
        self.names = Arc::new(ColumnNames::new(self.settings.column_names().to_vec()));
        for view in self.all_views() {
            let mut v = view.write().unwrap();
            v.set_rules(&rules);
            v.set_names(self.names.clone());
        }
        self.apply_pattern_all();
        if self.priority().is_empty() {
            self.only_priority_on = false;
        }
        self.apply_columns();
        self.forget_aux();
        if !self.aux_enabled() {
            self.aux_on = false;
        }
        if self.settings.values().file_pattern != self.pattern_in_use {
            let pattern = self.settings.values().file_pattern.clone();
            self.set_file_pattern(&pattern);
        } else {
            self.show_current();
        }
    }

    /// 設定画面の OK。変わったものだけ反映する（文字サイズとテーマは画面が別に変える）。
    pub fn apply_settings_change(&mut self, change: SettingsChange) {
        self.settings.set_c_source_file(py_strip(&change.c_source_file));
        self.settings.set_c_source_spec(&change.c_source_spec);
        if change.names.as_slice() != self.settings.column_names() {
            self.set_column_names(change.names);
        }
        let pattern = py_strip(&change.file_pattern);
        let pattern = if pattern.is_empty() { DEFAULT_FILE_PATTERN } else { pattern };
        if pattern != self.settings.values().file_pattern {
            self.set_file_pattern(pattern);
        }
        let mut aux = change.aux;
        aux.file_name = py_strip(&aux.file_name).to_owned();
        if aux != self.settings.values().aux {
            self.set_aux_settings(&aux);
        }
        let mut pattern = change.pattern;
        pattern.time_cell = py_strip(&pattern.time_cell).to_uppercase();
        pattern.column_cell = py_strip(&pattern.column_cell).to_uppercase();
        for special in &mut pattern.special {
            // 値が空・同じ値の 2 つ目は捨てる
            let mut seen = std::collections::HashSet::new();
            special.colors.retain(|(value, _)| {
                let key = value_key_text(value);
                !key.is_empty() && seen.insert(key)
            });
        }
        if pattern != self.settings.values().pattern {
            self.set_pattern_settings(&pattern);
        }
    }

    /// 今の表のファイル名（全部つなげて表示中は「全部 n ファイル」）。
    pub fn current_file_name(&self) -> String {
        if self.showing_combined() {
            if let Some((table, _)) = &self.combined {
                return format!("全部 {} ファイル", table.parts.len());
            }
        }
        self.tabs
            .get(self.tab_index)
            .and_then(|t| t.entry.path.file_name())
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_default()
    }

    // ---- 画面に渡す状態 ----

    fn status(&self, view: &TableView) -> String {
        let total = view.data().row_count();
        let filtered = match (view.change_excluded.is_some(), view.color_filter().is_some()) {
            (true, true) => Some("変化あり・色で絞り込み"),
            (true, false) => Some("変化あり"),
            (false, true) => Some("色で絞り込み"),
            (false, false) => None,
        };
        let mut rows = match filtered {
            Some(label) => format!("{label} {} / {} 行", format_count(view.visible_row_count()), format_count(total)),
            None => format!("{} 行", format_count(total)),
        };
        if view.highlight_excluded.is_some() {
            rows += "（変化したセルを強調）";
        }
        let all_columns = view.data().column_count();
        let columns = if view.only_priority || !view.filter_text.is_empty() {
            let mut text = format!("表示 {} / {} 列", format_count(view.column_count()), format_count(all_columns));
            if !view.filter_text.is_empty() {
                text += "（列名フィルタ中）";
            }
            text
        } else {
            format!("{} 列", format_count(all_columns))
        };
        let (name, encoding, delimiter) = match view.data() {
            Data::Combined(table) => (format!("全部 {} ファイル", table.parts.len()), table.encoding.clone(), table.delimiter.clone()),
            Data::Single(result) => {
                let name = self
                    .tabs
                    .get(self.tab_index)
                    .and_then(|t| t.entry.path.file_name())
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_default();
                (name, result.encoding.clone(), delimiter_name(result.delimiter))
            }
        };
        let mut parts = vec![name, rows, columns, encoding, format!("区切り: {delimiter}")];
        let aux = self.aux_status(view);
        if !aux.is_empty() {
            parts.insert(2, aux);
        }
        let pattern = self.pattern_status(view);
        if !pattern.is_empty() {
            parts.insert(2, pattern);
        }
        parts.join("   |   ")
    }

    fn warnings(&self, view: &TableView) -> Vec<String> {
        match view.data() {
            // つなげた表は、同じ名前の列の警告もファイルごとに warnings に入れてある。
            Data::Combined(table) => table.warnings.clone(),
            Data::Single(result) => {
                let mut warnings = result.warnings.clone();
                warnings.extend(duplicate_name_warning(&result.table.columns));
                warnings
            }
        }
    }

    /// 今の状態。知らせとメッセージは渡したら消す。
    pub fn snapshot(&mut self) -> Snapshot {
        let values = self.settings.values();
        let priority = &values.priority;
        let sets = &values.column_sets;
        let matched = if priority.is_empty() { None } else { matching_set(sets, priority) };
        let column_sets = sets
            .iter()
            .enumerate()
            .map(|(i, s)| SetItem {
                name: s.name.clone(),
                key: if i < MAX_SHORTCUT_SETS { format!("Ctrl+{}", i + 1) } else { String::new() },
                tip: describe_columns(&s.columns),
                checked: matched == Some(i),
            })
            .collect();
        let exclude_sets = values
            .exclude_sets
            .iter()
            .map(|s| SetItem {
                name: s.name.clone(),
                key: String::new(),
                tip: format!("{} 列を比べない: {}", s.columns.len(), describe_columns(&s.columns)),
                checked: false,
            })
            .collect();
        let exclude_index = find_by_name(&values.exclude_sets, &values.active_exclude_set).map_or(0, |i| i + 1);
        let table = self.current_view().map(|view| {
            let v = view.read().unwrap();
            let columns = (0..v.column_count())
                .map(|c| {
                    let (japanese, name) = v.header(c);
                    ColumnInfo { name, japanese, tooltip: v.header_tooltip(c), aux: v.is_aux_column(c) }
                })
                .collect();
            TableInfo {
                key: format!("{:p}:{}", Arc::as_ptr(&view), v.version()), // view_key と同じ
                row_count: v.row_count(),
                columns,
                fixed_count: v.fixed_column_count(),
                has_names: !self.names.is_empty(),
                warnings: self.warnings(&v),
                status: self.status(&v),
                combined: matches!(v.data(), Data::Combined(_)),
                has_manual_colors: !v.manual_colors().is_empty(),
                filter_text: v.filter_text.clone(),
                colors: v.color_counts().to_vec(),
                color_filter_on: v.color_filter().is_some(),
            }
        });
        let title = match &self.folder {
            Some(folder) => format!("{APP_TITLE} - {}", folder.display()),
            None => APP_TITLE.into(),
        };
        let existing = |path: &str| if !path.is_empty() && Path::new(path).is_dir() { path.to_owned() } else { String::new() };
        let open_start = match &self.folder {
            Some(folder) => folder.display().to_string(),
            None => existing(&values.last_folder),
        };
        let pattern_start = existing(if values.sets_file_folder.is_empty() { &values.last_folder } else { &values.sets_file_folder });
        Snapshot {
            title,
            open_start,
            pattern_start,
            priority_text: describe_columns(priority),
            default_set_name: self.default_set_name(),
            folder: self.folder.as_ref().map(|f| f.display().to_string()),
            file_label: self.file_label(),
            placeholder: if self.combining { String::new() } else { self.placeholder.clone() },
            tabs: self
                .tabs
                .iter()
                .map(|t| TabInfo {
                    number: t.entry.number.to_string(),
                    name: t.entry.path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default(),
                    key: t.entry.path.display().to_string(),
                })
                .collect(),
            tab_index: self.tab_index,
            show_tabs: !self.combined_on,
            filter_text: self.current_filter_text(),
            table,
            change_filter: self.change_filter_on,
            change_highlight: self.change_highlight_on,
            only_priority: self.only_priority_on,
            only_priority_enabled: !priority.is_empty(),
            aux_on: self.aux_on,
            aux_enabled: self.aux_enabled(),
            aux_tip: self.aux_tip(),
            combined_on: self.combined_on,
            combined_enabled: self.combined_enabled(),
            combining: self.combining,
            has_priority: !priority.is_empty(),
            column_sets,
            set_index: if priority.is_empty() { 0 } else { matched.map_or(-1, |i| i as i64 + 1) },
            exclude_sets,
            exclude_index,
            has_pattern: self.pattern.is_some(),
            last_row_color: self.last_row_color.clone(),
            notices: std::mem::take(&mut self.notices),
            messages: std::mem::take(&mut self.messages),
        }
    }
}

/// 右クリックのメニューの項目（画面がそのまま出す）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MenuEntry {
    Item { id: String, text: String, enabled: bool },
    Separator,
}

impl MenuEntry {
    fn item(id: &str, text: &str) -> Self {
        Self::Item { id: id.into(), text: text.into(), enabled: true }
    }

    fn disabled(text: &str) -> Self {
        Self::Item { id: String::new(), text: text.into(), enabled: false }
    }
}

fn set_color(colors: &mut HashMap<usize, String>, row: usize, color: Option<&str>) {
    match color {
        Some(c) => {
            colors.insert(row, c.to_owned());
        }
        None => {
            colors.remove(&row);
        }
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TabInfo {
    pub number: String,
    pub name: String,
    /// タブの表示の状態（スクロール・列幅）を覚えるための鍵
    pub key: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ColumnInfo {
    pub name: String,
    pub japanese: String,
    pub tooltip: String,
    pub aux: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TableInfo {
    /// 表が変わったら変わる鍵（画面はこれが変わったら覚えたセルを捨てる）
    pub key: String,
    pub row_count: usize,
    pub columns: Vec<ColumnInfo>,
    pub fixed_count: usize,
    pub has_names: bool,
    pub warnings: Vec<String>,
    pub status: String,
    pub combined: bool,
    pub has_manual_colors: bool,
    pub filter_text: String,
    /// 色の絞り込みの一覧（今の表にある色と行数）
    pub colors: Vec<ColorCount>,
    pub color_filter_on: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SetItem {
    pub name: String,
    pub key: String,
    pub tip: String,
    pub checked: bool,
}

/// 設定画面で決めたもの（文字サイズとテーマを除く）。
#[derive(Debug, Clone, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SettingsChange {
    pub c_source_file: String,
    pub c_source_spec: CSourceSpec,
    pub names: Vec<Entry>,
    pub file_pattern: String,
    pub aux: AuxSettings,
    pub pattern: PatternSettings,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Snapshot {
    pub title: String,
    /// 「フォルダを開く」で最初に出すフォルダ（なければ空）
    pub open_start: String,
    /// 「試験パターン取り込み」で最初に出すフォルダ（なければ空）
    pub pattern_start: String,
    /// 今の優先列の並び（列セットを保存するときに見せる）
    pub priority_text: String,
    /// 「今の並びを列セットに保存」で最初に出す名前
    pub default_set_name: String,
    pub folder: Option<String>,
    pub file_label: String,
    pub placeholder: String,
    pub tabs: Vec<TabInfo>,
    pub tab_index: usize,
    pub show_tabs: bool,
    pub filter_text: String,
    pub table: Option<TableInfo>,
    pub change_filter: bool,
    pub change_highlight: bool,
    pub only_priority: bool,
    pub only_priority_enabled: bool,
    pub aux_on: bool,
    pub aux_enabled: bool,
    pub aux_tip: String,
    pub combined_on: bool,
    pub combined_enabled: bool,
    pub combining: bool,
    pub has_priority: bool,
    pub column_sets: Vec<SetItem>,
    /// ツールバーの列セットの選択（0 は優先列なし、-1 は未保存の並び）
    pub set_index: i64,
    pub exclude_sets: Vec<SetItem>,
    /// 0 は除外なし
    pub exclude_index: usize,
    pub has_pattern: bool,
    pub last_row_color: Option<String>,
    pub notices: Vec<Notice>,
    pub messages: Vec<Message>,
}

#[cfg(test)]
mod tests {
    //! Python 版の画面の試験（test_gui.py など）のうち、画面に関係しない部分を移したもの。
    use super::*;
    use crate::coloring::Condition;
    use crate::combined::load_and_combine;
    use crate::pattern_import::PatternSettings;
    use std::sync::atomic::AtomicBool;
    use tempfile::TempDir;

    fn session(dir: &TempDir) -> Session {
        Session::new(AppSettings::new(dir.path().join("settings.toml")))
    }

    fn folder(dir: &TempDir) -> PathBuf {
        let data = dir.path().join("data");
        std::fs::create_dir(&data).unwrap();
        let header = "id,date,name,city,score,memo\n";
        std::fs::write(data.join("OC_1.csv"), format!("{header}1,d1,Bob,Tokyo,10,x\n2,d2,alice,Osaka,,y\n3,d3,Carol,Nagoya,9,z\n")).unwrap();
        let text = format!("{header}1,d1,山田,東京,5,メモ\n");
        let (sjis, _, _) = encoding_rs::SHIFT_JIS.encode(&text);
        std::fs::write(data.join("OC_2.csv"), sjis).unwrap();
        std::fs::write(data.join("OC_10.csv"), "a;b;c;d\n1;2;3;4\n").unwrap();
        std::fs::write(data.join("note.csv"), "x\n").unwrap();
        data
    }

    fn tab_labels(s: &mut Session) -> Vec<String> {
        s.snapshot().tabs.into_iter().map(|t| t.number).collect()
    }

    fn column_names(s: &Session) -> Vec<String> {
        let view = s.current_view().unwrap();
        let v = view.read().unwrap();
        (0..v.column_count()).map(|c| v.column_name(c).to_owned()).collect()
    }

    fn background(s: &Session, row: usize) -> Option<String> {
        s.current_view().unwrap().read().unwrap().row_color(row).map(str::to_owned)
    }

    fn strings(items: &[&str]) -> Vec<String> {
        items.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn open_folder_shows_numbered_tabs_and_loads_lazily() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        assert_eq!(tab_labels(&mut s), ["1", "2", "10"]);
        assert_eq!(s.tab_index(), 0);
        assert!(s.tabs[0].result.is_some());
        assert!(s.tabs[1].result.is_none()); // まだ開いていないタブは読まない
        let table = s.snapshot().table.unwrap();
        assert_eq!((table.row_count, table.columns.len(), table.fixed_count), (3, 6, 3));
    }

    #[test]
    fn color_filter_kept_per_tab_and_from_menu() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        s.color_rows(&[0, 2], Some("#FF0000"));
        let menu = s.cell_menu(&[1], true, false);
        assert!(menu.iter().any(|m| matches!(m, MenuEntry::Item { id, text, .. } if id == "ctx_color_only" && text == "この行と同じく色のない行だけ表示")));
        assert!(!menu.iter().any(|m| matches!(m, MenuEntry::Item { id, .. } if id == "ctx_color_all")));

        s.color_filter_from_rows(&[0]);
        let table = s.snapshot().table.unwrap();
        assert_eq!(table.row_count, 2);
        assert!(table.color_filter_on);
        assert!(table.status.contains("色で絞り込み 2 / 3 行"), "{}", table.status);
        assert_eq!(table.colors.iter().map(|c| (c.color.as_str(), c.count, c.checked)).collect::<Vec<_>>(), [("#ff0000", 2, true), ("", 1, false)]);
        let menu = s.cell_menu(&[0, 1], true, false);
        assert!(menu.iter().any(|m| matches!(m, MenuEntry::Item { id, text, .. } if id == "ctx_color_only" && text == "2 行と同じ色の行だけ表示")));
        assert!(menu.iter().any(|m| matches!(m, MenuEntry::Item { id, .. } if id == "ctx_color_all")));

        s.select_tab(1); // ほかのタブは絞り込まない
        assert!(!s.snapshot().table.unwrap().color_filter_on);
        s.select_tab(0);
        assert_eq!(s.snapshot().table.unwrap().row_count, 2);

        s.color_rows(&[0], None); // 色を外した行は消える
        assert_eq!(s.snapshot().table.unwrap().row_count, 1);
        s.set_color_filter(Some(vec!["".into(), "#ff0000".into()]));
        assert_eq!(s.snapshot().table.unwrap().row_count, 3);
        s.set_color_filter(None);
        let table = s.snapshot().table.unwrap();
        assert!(!table.color_filter_on && table.status.contains("3 行"));
    }

    #[test]
    fn filter_kept_per_tab() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        s.set_filter_text("CIT");
        assert_eq!(column_names(&s), ["id", "date", "name", "city"]);
        let snap = s.snapshot();
        assert_eq!(snap.table.as_ref().unwrap().row_count, 3); // 行は減らさない
        assert!(snap.table.unwrap().status.contains("表示 4 / 6 列（列名フィルタ中）"));

        s.select_tab(1);
        assert_eq!(s.snapshot().filter_text, "");
        assert_eq!(column_names(&s).len(), 6);

        s.select_tab(0);
        assert_eq!(s.snapshot().filter_text, "CIT");
        assert_eq!(column_names(&s), ["id", "date", "name", "city"]);
    }

    #[test]
    fn column_filter_matches_japanese_names() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        s.set_column_names(vec![("score".into(), "得点".into()), ("memo".into(), "備考".into())]);
        s.set_filter_text("得");
        assert_eq!(column_names(&s), ["id", "date", "name", "score"]);
        s.set_filter_text("zzz"); // 当てはまらなければ固定列だけ
        assert_eq!(column_names(&s), ["id", "date", "name"]);
    }

    #[test]
    fn priority_columns_shared_and_persisted() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        s.set_priority(&strings(&["score", "missing", "id"]));
        assert_eq!(column_names(&s), ["id", "date", "name", "score", "city", "memo"]);
        assert_eq!(AppSettings::new(dir.path().join("settings.toml")).values().priority, ["score", "missing", "id"]);
        s.select_tab(1);
        assert_eq!(column_names(&s)[3], "score");
    }

    #[test]
    fn column_sets_switch_and_save() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.set_column_sets(&[
            ColumnSet { name: "金額".into(), columns: strings(&["score", "memo"]) },
            ColumnSet { name: "場所".into(), columns: strings(&["city", "ない列"]) },
        ]);
        s.open_folder(&folder(&dir));
        let snap = s.snapshot();
        assert_eq!(snap.set_index, 0);
        assert_eq!(snap.column_sets.iter().map(|i| i.key.as_str()).collect::<Vec<_>>(), ["Ctrl+1", "Ctrl+2"]);

        s.apply_column_set(1);
        assert_eq!(column_names(&s)[3], "city");
        let snap = s.snapshot();
        assert_eq!(snap.set_index, 2);
        assert!(snap.notices[0].text.contains("このファイルにない列は無視: ない列"));

        s.apply_column_set(5);
        assert!(s.snapshot().notices[0].text.contains("6 番目の列セットはありません"));

        s.set_priority(&strings(&["memo"]));
        assert_eq!(s.snapshot().set_index, -1); // 未保存の並び
        assert_eq!(s.default_set_name(), "セット3");
        assert!(s.set_name_conflicts("金額"));
        s.save_column_set("新しい");
        let snap = s.snapshot();
        assert_eq!(snap.set_index, 3);
        assert!(snap.notices[0].text.contains("（Ctrl+3）"));
        assert_eq!(s.default_set_name(), "新しい");

        s.set_only_priority(true);
        assert_eq!(column_names(&s), ["id", "date", "name", "memo"]);
        s.clear_priority();
        assert!(!s.only_priority_on);
        assert_eq!(column_names(&s).len(), 6);
    }

    #[test]
    fn reload_keeps_state_and_picks_up_new_files() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        let data = folder(&dir);
        s.open_folder(&data);
        s.select_tab(2);
        s.set_filter_text("zzz");
        std::fs::write(data.join("OC_3.csv"), "x,y\n1,2\n").unwrap();
        std::fs::remove_file(data.join("OC_2.csv")).unwrap();

        s.reload();

        assert_eq!(tab_labels(&mut s), ["1", "3", "10"]);
        assert_eq!(s.tab_index(), 2);
        assert_eq!(s.tabs[2].filter_text, "zzz");
        assert!(s.tabs[0].result.is_none()); // 読み直しは開いたときに
    }

    #[test]
    fn color_rules_apply_to_all_tabs_and_persist() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        let rule = ColorRule {
            name: "大阪".into(),
            color: "#ffcc00".into(),
            conditions: vec![Condition::new("city", "equals", "osaka", "")],
            enabled: true,
            match_any: false,
        };
        s.set_color_rules(&[rule]);
        assert_eq!((0..3).map(|r| background(&s, r)).collect::<Vec<_>>(), [None, Some("#ffcc00".into()), None]);
        assert_eq!(AppSettings::new(dir.path().join("settings.toml")).values().color_rules[0].name, "大阪");

        s.set_filter_text("memo"); // 列が減っても色は行に付いていく
        assert_eq!(background(&s, 1).as_deref(), Some("#ffcc00"));
        s.set_filter_text("");

        s.select_tab(1);
        assert_eq!(background(&s, 0), None);
    }

    #[test]
    fn manual_colors_win_over_rules_and_clear_on_reload() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        let rule = ColorRule {
            name: "全部".into(),
            color: "#cccccc".into(),
            conditions: vec![Condition::new("id", "not_empty", "", "")],
            enabled: true,
            match_any: false,
        };
        s.set_color_rules(&[rule]);
        s.color_rows(&[0, 2], Some("#ff0000"));
        assert_eq!(
            (0..3).map(|r| background(&s, r)).collect::<Vec<_>>(),
            [Some("#ff0000".into()), Some("#cccccc".into()), Some("#ff0000".into())]
        );
        let view = s.current_view().unwrap();
        assert_eq!(view.read().unwrap().row_colors(0).unwrap().1, "#ffffff"); // 濃い背景には白い文字
        assert_eq!(s.last_row_color(), Some("#ff0000"));

        s.color_rows(&[2], None);
        assert_eq!(background(&s, 2).as_deref(), Some("#cccccc"));

        s.select_tab(1);
        s.select_tab(0); // タブを移っても残る
        assert_eq!(background(&s, 0).as_deref(), Some("#ff0000"));
        assert!(s.snapshot().table.unwrap().has_manual_colors);

        s.reload();
        assert_eq!(background(&s, 0).as_deref(), Some("#cccccc"));
    }

    #[test]
    fn view_key_changes_when_contents_change() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        let first = s.snapshot().table.unwrap().key;
        assert_eq!(s.snapshot().table.unwrap().key, first);
        s.color_rows(&[0], Some("#ff0000"));
        assert_ne!(s.snapshot().table.unwrap().key, first);
    }

    #[test]
    fn folder_without_matches_shows_message() {
        let dir = TempDir::new().unwrap();
        let empty = dir.path().join("empty");
        std::fs::create_dir(&empty).unwrap();
        let mut s = session(&dir);
        s.open_folder(&empty);
        let snap = s.snapshot();
        assert!(snap.tabs.is_empty() && snap.table.is_none());
        assert!(snap.placeholder.contains("見つかりませんでした"));
    }

    #[test]
    fn jump_to_number_and_step() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        s.jump_to_number("10");
        assert_eq!(s.tab_index(), 2);
        s.jump_to_number("7");
        assert_eq!(s.tab_index(), 2);
        assert!(s.snapshot().notices[0].text.contains("番号 7 のファイルはありません"));
        s.step_tab(1, 0);
        assert_eq!(s.tab_index(), 0);
        s.step_tab(-1, 0);
        assert_eq!(s.tab_index(), 2);
    }

    #[test]
    fn file_pattern_change_reloads_folder() {
        let dir = TempDir::new().unwrap();
        let data = folder(&dir);
        std::fs::write(data.join("LOG_7.csv"), "a,b\n1,2\n").unwrap();
        let mut s = session(&dir);
        s.open_folder(&data);
        assert_eq!(tab_labels(&mut s), ["1", "2", "10"]);

        s.set_file_pattern("LOG_#.csv");
        assert_eq!(s.settings.values().file_pattern, "LOG_#.csv");
        assert_eq!(tab_labels(&mut s), ["7"]);
        assert!(s.file_label().contains("LOG_数字.csv"));

        s.set_file_pattern("NONE_#.csv");
        assert!(s.snapshot().placeholder.contains("NONE_数字.csv が見つかりませんでした"));

        let path = s.settings.path.clone();
        let text = std::fs::read_to_string(&path).unwrap();
        std::fs::write(&path, text.replace("file_pattern = \"NONE_#.csv\"", "file_pattern = \"壊れた値\"")).unwrap();
        s.reload_settings_file(); // # がない値は標準に戻し、フォルダを読み直す
        assert_eq!(s.settings.values().file_pattern, "OC_#.csv");
        assert_eq!(tab_labels(&mut s), ["1", "2", "10"]);
    }

    #[test]
    fn settings_file_reload_picks_up_priority() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        let path = s.settings.path.clone();
        let text = std::fs::read_to_string(&path).unwrap();
        std::fs::write(&path, text.replacen("columns = []", "columns = [\"score\"]", 1)).unwrap();
        s.reload_settings_file();
        assert_eq!(s.settings.values().priority, ["score"]);
        assert_eq!(column_names(&s)[3], "score");
        assert!(s.snapshot().notices.iter().any(|n| n.text.contains("読み直しました")));
    }

    #[test]
    fn settings_dialog_applies_only_what_changed() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        let values = s.settings.values().clone();
        let mut pattern = values.pattern.clone();
        pattern.time_cell = " b3 ".into();
        pattern.special = vec![crate::pattern_import::SpecialColumn {
            column: "mode".into(),
            colors: vec![
                ("1".into(), "#ff0000".into()),
                ("".into(), "#00ff00".into()),
                ("1.0".into(), "#0000ff".into()),
                ("2".into(), "#ffffff".into()),
            ],
        }];
        s.apply_settings_change(SettingsChange {
            c_source_file: "  C:/src/names.c ".into(),
            c_source_spec: values.c_source_spec.clone(),
            names: vec![("score".into(), "点数".into())],
            file_pattern: "  ".into(), // 空欄は標準の形
            aux: values.aux.clone(),
            pattern,
        });
        let values = s.settings.values();
        assert_eq!(values.c_source_file, "C:/src/names.c");
        assert_eq!(values.file_pattern, "OC_#.csv");
        assert_eq!(values.pattern.time_cell, "B3");
        // 空の値と、value_key で同じになる 2 つ目は捨てる
        let colors: Vec<&str> = values.pattern.special[0].colors.iter().map(|(v, _)| v.as_str()).collect();
        assert_eq!(colors, ["1", "2"]);
        assert_eq!(s.column_label("score"), "score（点数）");
        assert_eq!(tab_labels(&mut s), ["1", "2", "10"]); // ファイル名の形は変わらないので読み直さない
        assert_eq!(s.current_file_name(), "OC_1.csv");

        let mut change = SettingsChange {
            c_source_file: String::new(),
            c_source_spec: s.settings.values().c_source_spec.clone(),
            names: s.settings.column_names().to_vec(),
            file_pattern: "LOG_#.csv".into(),
            aux: s.settings.values().aux.clone(),
            pattern: s.settings.values().pattern.clone(),
        };
        change.aux.file_name = " event.csv ".into();
        s.apply_settings_change(change);
        assert_eq!(s.settings.values().aux.file_name, "event.csv");
        assert!(tab_labels(&mut s).is_empty()); // 新しい形で読み直した
    }

    fn combine(s: &mut Session) {
        let items = s.take_combine_request().expect("つなげる依頼");
        let table = Arc::new(load_and_combine(items, &|_, _| {}, &AtomicBool::new(false)).unwrap());
        let view = s.recipe().build(Data::Combined(table.clone()));
        s.finish_combine(Some((table, view)));
    }

    #[test]
    fn combined_view_colors_jump_and_location() {
        let dir = TempDir::new().unwrap();
        let data = dir.path().join("data");
        std::fs::create_dir(&data).unwrap();
        std::fs::write(data.join("OC_1.csv"), "id,date,name,v\n1,d,a,1\n2,d,a,2\n").unwrap();
        std::fs::write(data.join("OC_2.csv"), "id,date,name,v\n3,d,a,3\n").unwrap();
        let mut s = session(&dir);
        s.open_folder(&data);
        s.set_combined(true);
        assert!(s.combining() && s.snapshot().table.is_none());
        combine(&mut s);
        let snap = s.snapshot();
        assert!(!snap.show_tabs && snap.combined_on);
        let table = snap.table.unwrap();
        assert_eq!(table.row_count, 3);
        assert!(table.status.starts_with("全部 2 ファイル"));
        assert_eq!(s.location(2), "OC_2.csv の 1 行目");

        assert_eq!(s.jump_to_number("2"), Some(2));
        assert_eq!(s.step_tab(1, 2), Some(0));

        // つなげた表でつけた色はファイルのタブに付き、タブに戻っても残る
        s.color_rows(&[2], Some("#ff0000"));
        s.set_combined(false);
        assert!(AppSettings::new(dir.path().join("settings.toml")).values().combine_files == false);
        s.select_tab(1);
        assert_eq!(background(&s, 0).as_deref(), Some("#ff0000"));
        assert!(s.tabs[1].result.is_some()); // つなげたときに読んだものを使う
    }

    #[test]
    fn cancel_combine_returns_to_tabs() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        s.set_combined(true);
        s.take_combine_request().unwrap();
        s.cancel_combine();
        let snap = s.snapshot();
        assert!(!snap.combined_on && !snap.combining && snap.show_tabs);
        assert!(snap.table.is_some());
        // 覚えた設定はオンのまま（次にフォルダを開くとまたつなげる）
        assert!(s.settings.values().combine_files);
    }

    // ---- 変化フィルタ（test_change_filter.py） ----

    const RAW: &str = "no,time,label,tick,speed,mode,note\n\
        1,t1,a,100,\"1,000\",ON,\n\
        2,t2,b,101,1000,ON,\n\
        3,t3,c,102,1000.0,OFF,\n\
        4,t4,d,103,1000,OFF,\n\
        5,t5,e,104,1200,OFF,x\n\
        6,t6,f,105,1200,OFF,\n";

    fn change_folder(dir: &TempDir) -> PathBuf {
        let data = dir.path().join("data");
        std::fs::create_dir(&data).unwrap();
        std::fs::write(data.join("OC_1.csv"), RAW).unwrap();
        std::fs::write(data.join("OC_2.csv"), RAW).unwrap();
        data
    }

    fn shown_rows(s: &Session) -> Vec<isize> {
        let view = s.current_view().unwrap();
        let v = view.read().unwrap();
        (0..v.row_count()).map(|r| v.source_row(r)).collect()
    }

    fn status(s: &mut Session) -> String {
        s.snapshot().table.unwrap().status
    }

    fn changed(s: &Session, row: usize, name: &str) -> bool {
        let view = s.current_view().unwrap();
        let v = view.read().unwrap();
        let column = (0..v.column_count()).find(|&c| v.column_name(c) == name).unwrap();
        v.is_changed_cell(row, column)
    }

    fn every_time() -> Vec<ColumnSet> {
        vec![ColumnSet { name: "毎回".into(), columns: strings(&["tick"]) }]
    }

    #[test]
    fn change_filter_exclude_set_and_status() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.settings.set_exclude_sets(&every_time());
        s.open_folder(&change_folder(&dir));
        assert!(!s.snapshot().change_filter); // 起動時はオフ
        assert_eq!(shown_rows(&s), [0, 1, 2, 3, 4, 5]);

        s.set_change_filter(true);
        assert_eq!(shown_rows(&s), [0, 1, 2, 3, 4, 5]); // 除外なしでは tick が毎回変わる
        assert!(status(&mut s).contains("変化あり 6 / 6 行"));

        s.set_active_exclude_set("毎回");
        assert_eq!(s.snapshot().exclude_index, 1);
        assert_eq!(shown_rows(&s), [0, 2, 4, 5]);
        assert!(status(&mut s).contains("変化あり 4 / 6 行"));

        s.set_filter_text("NOTE"); // 表示している列（note）だけを比べる
        assert_eq!(shown_rows(&s), [0, 4, 5]);
        let text = status(&mut s);
        assert!(text.contains("（列名フィルタ中）") && text.contains("表示 4 / 7 列"));

        s.select_tab(1); // オン／オフは全タブ共通
        assert_eq!(shown_rows(&s), [0, 2, 4, 5]);

        s.set_change_filter(false);
        assert_eq!(shown_rows(&s), [0, 1, 2, 3, 4, 5]);
        s.select_tab(0);
        assert_eq!(shown_rows(&s), [0, 1, 2, 3, 4, 5]); // 列名フィルタは行を減らさない
    }

    #[test]
    fn changed_cells_are_marked_only_when_on() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.settings.set_exclude_sets(&every_time());
        s.set_active_exclude_set("毎回");
        s.open_folder(&change_folder(&dir));
        assert!(!changed(&s, 4, "speed")); // オフのときは目立たせない

        s.set_change_filter(true);
        let row = shown_rows(&s).iter().position(|&r| r == 4).unwrap();
        assert!(changed(&s, row, "speed"));
        assert!(!changed(&s, row, "tick")); // 除外した列は目立たせない
        assert!(!changed(&s, 0, "speed")); // 先頭の行
        assert!(!changed(&s, row, "mode"));
    }

    #[test]
    fn highlight_marks_changed_cells_and_keeps_all_rows() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.settings.set_exclude_sets(&every_time());
        s.set_active_exclude_set("毎回");
        s.open_folder(&change_folder(&dir));

        s.set_change_highlight(true);
        assert_eq!(shown_rows(&s), [0, 1, 2, 3, 4, 5]); // 行は減らさない
        assert!(changed(&s, 4, "speed")); // 1000 → 1200
        assert!(!changed(&s, 1, "speed")); // 1,000 と 1000 は同じ
        assert!(changed(&s, 2, "mode")); // ON → OFF
        assert!(!changed(&s, 1, "tick")); // 除外リストの列は強調しない
        assert!(!changed(&s, 0, "speed"));
        assert!(status(&mut s).contains("6 行（変化したセルを強調）"));

        s.set_filter_text("note");
        assert!(changed(&s, 4, "note"));
        s.set_filter_text("");

        s.set_change_filter(true); // 両方オン
        assert_eq!(shown_rows(&s), [0, 2, 4, 5]);
        s.set_change_filter(false);
        assert!(changed(&s, 4, "speed")); // 強調はまだオン

        s.select_tab(1);
        assert!(changed(&s, 4, "speed"));
        s.set_change_highlight(false);
        assert!(!changed(&s, 4, "speed"));
    }

    #[test]
    fn change_filter_survives_reload_and_missing_set_means_none() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&change_folder(&dir));
        s.set_change_filter(true);
        s.reload();
        assert!(s.change_filter_on);
        assert!(status(&mut s).contains("変化あり"));
        s.set_active_exclude_set("ない名前"); // 消えたリストは除外なし扱い
        assert_eq!(s.snapshot().exclude_index, 0);
        assert_eq!(s.change_excluded(), Some(BTreeSet::new()));
    }

    #[test]
    fn only_priority_hides_rest_and_limits_change_filter() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&change_folder(&dir));
        assert!(!s.snapshot().only_priority_enabled); // 優先列なしでは押せない
        s.set_only_priority(true);
        assert!(!s.only_priority_on);

        s.set_priority(&strings(&["mode", "tick"]));
        s.set_only_priority(true);
        assert!(s.only_priority_on);
        assert_eq!(column_names(&s), ["no", "time", "label", "mode", "tick"]);
        assert!(status(&mut s).contains("表示 5 / 7 列"));

        s.settings.set_exclude_sets(&every_time());
        s.set_active_exclude_set("毎回");
        s.set_change_filter(true);
        assert_eq!(shown_rows(&s), [0, 2]); // 表示している列（mode）だけを比べる

        s.set_only_priority(false);
        assert_eq!(shown_rows(&s), [0, 2, 4, 5]);
        assert_eq!(column_names(&s).last().unwrap(), "note");

        s.set_only_priority(true);
        s.select_tab(1); // 全タブ共通
        assert_eq!(column_names(&s), ["no", "time", "label", "mode", "tick"]);

        s.clear_priority(); // 優先列を外すと自動でオフ
        assert!(!s.only_priority_on);
        assert_eq!(column_names(&s).len(), 7);
    }

    // ---- 補助 CSV（test_aux_csv.py） ----

    const MAIN: &str = "time,no,label,speed,mode\n09:00,1,a,10,ON\n09:02,2,b,12,ON\n09:05,3,c,12,OFF\n";
    const AUX: &str = "time,event,level\n09:03,警報A,2\n09:01,操作B,1\n09:05,同時刻,3\n";

    fn aux_folder(dir: &TempDir) -> PathBuf {
        let data = dir.path().join("data");
        std::fs::create_dir(&data).unwrap();
        std::fs::write(data.join("OC_1.csv"), MAIN).unwrap();
        std::fs::write(data.join("OC_2.csv"), "x,y\n1,2\n").unwrap();
        std::fs::write(data.join("event.csv"), AUX).unwrap();
        data
    }

    fn labels(s: &Session) -> Vec<String> {
        let view = s.current_view().unwrap();
        let v = view.read().unwrap();
        (0..v.row_count()).map(|r| v.row_label(r)).collect()
    }

    fn aux_file(name: &str) -> AuxSettings {
        AuxSettings { file_name: name.into(), ..AuxSettings::default() }
    }

    #[test]
    fn aux_gap_rows_go_to_head_of_next_tab() {
        let dir = TempDir::new().unwrap();
        let data = dir.path().join("gap");
        std::fs::create_dir(&data).unwrap();
        std::fs::write(data.join("OC_1.csv"), "time,v\n09:00,a\n09:05,b\n").unwrap();
        std::fs::write(data.join("OC_2.csv"), "time,v\n09:10,c\n09:20,d\n").unwrap();
        std::fs::write(data.join("OC_3.csv"), "time,v\n09:30,e\n").unwrap();
        std::fs::write(
            data.join("event.csv"),
            "time,event\n08:50,前\n09:03,1\n09:05,1末\n09:07,すき間\n09:15,2\n09:25,すき間2\n09:40,後\n",
        )
        .unwrap();
        let mut s = session(&dir);
        s.open_folder(&data);
        s.set_aux_settings(&aux_file("event.csv"));
        s.set_aux_insert(true);
        assert_eq!(labels(&s), ["補1", "1", "補2", "2", "補3"]);
        s.select_tab(2); // 先に後ろのタブを開いても、前のタブのキーを読んで決める
        assert_eq!(labels(&s), ["補6", "1", "補7"]);
        s.select_tab(1);
        assert_eq!(labels(&s), ["補4", "1", "補5", "2"]);
    }

    #[test]
    fn aux_toggle_status_and_reload() {
        let dir = TempDir::new().unwrap();
        let data = aux_folder(&dir);
        let mut s = session(&dir);
        s.open_folder(&data);
        assert!(!s.snapshot().aux_enabled); // ファイル名を決めるまで押せない
        s.set_aux_insert(true);
        assert!(!s.aux_on);

        s.set_aux_settings(&aux_file("event.csv"));
        let snap = s.snapshot();
        assert!(snap.aux_enabled && !snap.aux_on);
        s.set_aux_insert(true);
        assert_eq!(labels(&s), ["1", "補2", "2", "補1", "3", "補3"]);
        assert!(status(&mut s).contains("補助 3 行を差し込み（キー: time ← time）"));

        s.select_tab(1); // 前のタブのいちばん大きいキー以下なので差し込まない
        assert_eq!(labels(&s), ["1"]);
        assert!(status(&mut s).contains("補助 0 行を差し込み"));
        s.select_tab(0);

        std::fs::write(data.join("event.csv"), "time,event\n09:04,追加\n").unwrap();
        s.reload(); // F5 で補助 CSV も読み直す
        assert_eq!(labels(&s), ["1", "2", "補1", "3"]);

        std::fs::remove_file(data.join("event.csv")).unwrap();
        s.reload();
        assert_eq!(labels(&s), ["1", "2", "3"]);
        assert!(status(&mut s).contains("差し込みなし: event.csv が見つかりません"));

        s.set_aux_settings(&AuxSettings::default()); // ファイル名を消すとオフ
        let snap = s.snapshot();
        assert!(!snap.aux_on && !snap.aux_enabled);
    }

    #[test]
    fn aux_missing_key_message() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.set_aux_settings(&AuxSettings { main_key: "time".into(), ..aux_file("event.csv") });
        s.open_folder(&aux_folder(&dir));
        s.set_aux_insert(true);
        s.select_tab(1);
        assert!(status(&mut s).contains("差し込みなし: キー列 time がありません"));
    }

    #[test]
    fn aux_with_change_filter_and_colors() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.set_aux_settings(&aux_file("event.csv"));
        s.settings.set_exclude_sets(&[ColumnSet { name: "速度".into(), columns: strings(&["speed"]) }]);
        s.set_active_exclude_set("速度");
        s.open_folder(&aux_folder(&dir));
        s.set_aux_insert(true);
        s.set_change_filter(true);
        assert_eq!(labels(&s), ["1", "補2", "補1", "3", "補3"]);
        assert!(status(&mut s).contains("変化あり 2 / 3 行"));

        s.color_rows(&[0, 1], Some("#ff0000")); // 補助の行（補2）には塗らない
        assert_eq!(s.tabs[0].manual_colors, HashMap::from([(0, "#ff0000".to_string())]));
    }

    #[test]
    fn aux_rows_all_go_into_combined_table() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.set_aux_settings(&aux_file("event.csv"));
        s.open_folder(&aux_folder(&dir));
        s.set_aux_insert(true);
        s.set_combined(true);
        combine(&mut s);
        let view = s.current_view().unwrap();
        assert_eq!(view.read().unwrap().aux_row_count(), 3);
        let aux_row = (0..view.read().unwrap().row_count()).find(|&r| view.read().unwrap().is_aux_row(r)).unwrap();
        assert_eq!(s.location(aux_row), "補助 CSV の行");
    }

    // ---- 試験パターン（test_pattern_import.py） ----

    fn pattern_file(name: &str) -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/patterns").join(name)
    }

    fn pattern_folder(dir: &TempDir) -> PathBuf {
        let data = dir.path().join("data");
        std::fs::create_dir(&data).unwrap();
        std::fs::write(
            data.join("OC_1.csv"),
            "id,date,name,mode,speed,12\n\
             1,2026-12-01 09:01:19.5,a,OFF,1,x\n\
             2,2026-12-01 09:01:20.1,b,OFF,1,x\n\
             3,2026-12-01 09:01:20.9,c,ON,1,x\n\
             4,2026-12-01 09:01:22.0,d,ON,2,x\n",
        )
        .unwrap();
        data
    }

    #[test]
    fn import_sets_priority_and_colors_rows() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&pattern_folder(&dir));
        s.set_pattern_settings(&PatternSettings {
            time_column: "date".into(),
            color: "#123456".into(),
            ..PatternSettings::default()
        });
        s.set_color_rules(&[ColorRule {
            name: "r".into(),
            color: "#ff0000".into(),
            conditions: vec![Condition::new("name", "equals", "b", "")],
            enabled: true,
            match_any: false,
        }]);
        assert!(s.import_test_pattern(&pattern_file("basic.xlsm")));
        assert_eq!(s.settings.values().priority, ["speed", "mode", "12"]);
        assert!(s.settings.values().column_sets.is_empty()); // 列セットには足さない
        let snap = s.snapshot();
        assert_eq!(snap.set_index, -1); // 未保存の並び
        assert!(snap.has_pattern);
        let rows: BTreeSet<usize> = s.current_view().unwrap().read().unwrap().pattern_rows().keys().copied().collect();
        assert_eq!(rows, BTreeSet::from([1, 2, 3]));
        assert_eq!(
            (0..4).map(|r| background(&s, r)).collect::<Vec<_>>(),
            [None, Some("#123456".into()), Some("#123456".into()), Some("#123456".into())] // ルールより強い
        );
        s.color_rows(&[1], Some("#00ff00"));
        assert_eq!(background(&s, 1).as_deref(), Some("#00ff00")); // 手でつけた色の方が強い
        assert!(status(&mut s).contains("試験パターン: 時刻 2 / 4 個が当てはまる"));

        s.clear_test_pattern();
        assert!(s.current_view().unwrap().read().unwrap().pattern_rows().is_empty());
        assert_eq!(background(&s, 2), None);
        assert!(!s.snapshot().has_pattern);
    }

    #[test]
    fn pattern_time_column_defaults_to_aux_key_and_waits_for_folder() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.set_aux_settings(&AuxSettings { main_key: "date".into(), ..AuxSettings::default() });
        assert!(s.import_test_pattern(&pattern_file("basic.xlsm"))); // フォルダを開く前
        assert!(s.snapshot().notices[0].text.contains("フォルダを開くと色をつけます"));
        s.open_folder(&pattern_folder(&dir));
        let rows: BTreeSet<usize> = s.current_view().unwrap().read().unwrap().pattern_rows().keys().copied().collect();
        assert_eq!(rows, BTreeSet::from([1, 2, 3]));
    }

    #[test]
    fn bad_pattern_file_shows_message() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        assert!(!s.import_test_pattern(&pattern_file("broken.xlsm")));
        let snap = s.snapshot();
        assert!(snap.messages[0].text.contains("開けませんでした"));
        assert!(!snap.has_pattern);
    }

    // ---- 右クリックのメニュー ----

    fn texts(menu: &[MenuEntry]) -> Vec<(String, bool)> {
        menu.iter()
            .filter_map(|e| match e {
                MenuEntry::Item { text, enabled, .. } => Some((text.clone(), *enabled)),
                MenuEntry::Separator => None,
            })
            .collect()
    }

    #[test]
    fn header_menu_toggles_priority() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        s.set_column_names(vec![("score".into(), "得点".into())]);
        let order = ("列の並び…".to_string(), true);
        assert_eq!(texts(&s.header_menu(0)), [("「id」は固定列です".to_string(), false), order.clone()]);
        assert_eq!(texts(&s.header_menu(4)), [("「score（得点）」を左へ優先表示".to_string(), true), order.clone()]);
        s.toggle_priority(4);
        assert_eq!(s.settings.values().priority, ["score"]);
        assert_eq!(column_names(&s)[3], "score");
        assert_eq!(
            texts(&s.header_menu(3)),
            [
                ("「score（得点）」の優先表示を解除".to_string(), true),
                ("優先列をすべて解除".to_string(), true),
                order
            ]
        );
        s.toggle_priority(3);
        assert!(s.settings.values().priority.is_empty());
        s.toggle_priority(0); // 固定列は足さない
        assert!(s.settings.values().priority.is_empty());
    }

    #[test]
    fn cell_menu_offers_row_colors() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.open_folder(&folder(&dir));
        assert_eq!(
            texts(&s.cell_menu(&[0], false, false)),
            [("このセルをコピー".to_string(), false), ("選択範囲をコピー\tCtrl+C".to_string(), false)]
        );
        let menu = texts(&s.cell_menu(&[0], true, true));
        assert_eq!(menu[2], ("この行に色をつける…".to_string(), true));
        assert_eq!(menu[3], ("この行の手動の色を外す".to_string(), false));
        s.color_rows(&[0], Some("#ff0000"));
        let menu = texts(&s.cell_menu(&[0, 1], true, true));
        assert_eq!(menu[2].0, "2 行を前回の色で塗る");
        assert_eq!(menu[4], ("2 行の手動の色を外す".to_string(), true));
        assert_eq!(menu[5], ("このタブの手動の色をすべて外す".to_string(), true));
    }

    #[test]
    fn cell_menu_refuses_aux_rows() {
        let dir = TempDir::new().unwrap();
        let mut s = session(&dir);
        s.set_aux_settings(&aux_file("event.csv"));
        s.open_folder(&aux_folder(&dir));
        s.set_aux_insert(true);
        assert_eq!(texts(&s.cell_menu(&[1], true, true))[2], ("補助 CSV の行には色をつけられません".to_string(), false));
    }
}
