//! 画面（React）から呼ぶコマンド。
//!
//! 画面の操作は act にまとめて送る。Rust は Session を動かし、新しい状態の写し（Snapshot）を返す。
//! 裏で状態が変わったとき（全部つなげ終わったなど）は "session" で Snapshot を知らせる。

use std::path::PathBuf;
use std::sync::atomic::Ordering;

use csv_viewer_core::coloring::ColorRule;
use csv_viewer_core::column_sets::ColumnSet;
use csv_viewer_core::session::{view_key, Session, SettingsChange, SharedView, Snapshot};
use csv_viewer_core::settings::{Theme, MAX_FONT_SIZE, MIN_FONT_SIZE};
use csv_viewer_core::view::CellRange;
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_clipboard_manager::ClipboardExt;

use crate::AppState;

/// 列幅を決めるときに見る先頭の行数（Python 版の WIDTH_SAMPLE_ROWS）。
const WIDTH_SAMPLE_ROWS: usize = 50;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StartupInfo {
    /// 起動したときの引数（開くフォルダと、計測モードの印）
    args: Vec<String>,
    theme: &'static str,
    /// 表の文字サイズ（pt）。None なら標準
    font_size: Option<u32>,
    min_font_size: u32,
    max_font_size: u32,
    settings_path: String,
    snapshot: Snapshot,
}

#[tauri::command]
pub fn startup(app: AppHandle, state: State<AppState>) -> StartupInfo {
    let mut session = state.session.lock().unwrap();
    let snapshot = session.snapshot();
    crate::menu::sync(&app, &snapshot);
    let values = session.settings.values();
    StartupInfo {
        args: std::env::args().skip(1).collect(),
        theme: values.theme.key(),
        font_size: values.font_size,
        min_font_size: MIN_FONT_SIZE,
        max_font_size: MAX_FONT_SIZE,
        settings_path: session.settings.path.display().to_string(),
        snapshot,
    }
}

/// 画面の操作。
#[derive(Debug, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum Action {
    /// 今の状態を返すだけ
    Refresh,
    /// フォルダを開く（ファイルならそのフォルダ）
    OpenPath { path: String },
    Reload,
    SelectTab { index: usize },
    /// 次・前のタブ（つなげた表なら次・前のファイルの先頭の行へ）
    StepTab { step: isize, row: usize },
    JumpToNumber { text: String },
    SetFilterText { text: String },
    SetChangeFilter { on: bool },
    SetChangeHighlight { on: bool },
    SetActiveExcludeSet { name: String },
    SetPriority { names: Vec<String> },
    /// 表示上の列を優先列の最後に足す（Some）か外す（None は外す）
    TogglePriority { column: usize },
    SetOnlyPriority { on: bool },
    ClearPriority,
    ApplyColumnSet { index: usize },
    SaveColumnSet { name: String },
    ColorRows { rows: Vec<usize>, color: Option<String> },
    ClearManualColors,
    /// 残す色（None で色の絞り込みをやめる。"" は色のない行）
    SetColorFilter { colors: Option<Vec<String>> },
    /// 表示上の行の色の行だけにする
    ColorFilterFromRows { rows: Vec<usize> },
    SetAuxInsert { on: bool },
    SetCombined { on: bool },
    CancelCombine,
    /// remember: 選んだフォルダを次の「試験パターン取り込み」で最初に出す（ドロップでは覚えない）
    ImportTestPattern { path: String, remember: bool },
    ClearTestPattern,
    ReloadSettingsFile,
    // ---- ダイアログの OK ----
    SetColumnSets { sets: Vec<ColumnSet> },
    SetExcludeSets { sets: Vec<ColumnSet>, active: String },
    SetColorRules { rules: Vec<ColorRule> },
    ApplySettings { change: SettingsChange },
    /// インポート／エクスポートで最後に使ったフォルダ
    SetSetsFileFolder { folder: String },
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ActResult {
    snapshot: Snapshot,
    /// 移る先の表示上の行（つなげた表でファイルを移ったとき）
    row: Option<usize>,
}

fn apply(session: &mut Session, action: Action) -> Option<usize> {
    match action {
        Action::Refresh => {}
        Action::OpenPath { path } => {
            let mut path = PathBuf::from(path);
            if path.is_file() {
                path.pop();
            }
            session.open_folder(&path);
        }
        Action::Reload => session.reload(),
        Action::SelectTab { index } => session.select_tab(index),
        Action::StepTab { step, row } => return session.step_tab(step, row),
        Action::JumpToNumber { text } => return session.jump_to_number(&text),
        Action::SetFilterText { text } => session.set_filter_text(&text),
        Action::SetChangeFilter { on } => session.set_change_filter(on),
        Action::SetChangeHighlight { on } => session.set_change_highlight(on),
        Action::SetActiveExcludeSet { name } => session.set_active_exclude_set(&name),
        Action::SetPriority { names } => session.set_priority(&names),
        Action::TogglePriority { column } => session.toggle_priority(column),
        Action::SetOnlyPriority { on } => session.set_only_priority(on),
        Action::ClearPriority => session.clear_priority(),
        Action::ApplyColumnSet { index } => session.apply_column_set(index),
        Action::SaveColumnSet { name } => session.save_column_set(&name),
        Action::ColorRows { rows, color } => session.color_rows(&rows, color.as_deref()),
        Action::ClearManualColors => session.clear_manual_colors(),
        Action::SetColorFilter { colors } => session.set_color_filter(colors),
        Action::ColorFilterFromRows { rows } => session.color_filter_from_rows(&rows),
        Action::SetAuxInsert { on } => session.set_aux_insert(on),
        Action::SetCombined { on } => session.set_combined(on),
        Action::CancelCombine => session.cancel_combine(),
        Action::ImportTestPattern { path, remember } => {
            let path = PathBuf::from(path);
            if remember {
                if let Some(parent) = path.parent() {
                    session.settings.set_sets_file_folder(&parent.display().to_string());
                }
            }
            session.import_test_pattern(&path);
        }
        Action::ClearTestPattern => session.clear_test_pattern(),
        Action::ReloadSettingsFile => session.reload_settings_file(),
        Action::SetColumnSets { sets } => session.set_column_sets(&sets),
        Action::SetExcludeSets { sets, active } => session.set_exclude_sets(&sets, &active),
        Action::SetColorRules { rules } => session.set_color_rules(&rules),
        Action::ApplySettings { change } => session.apply_settings_change(change),
        Action::SetSetsFileFolder { folder } => session.settings.set_sets_file_folder(&folder),
    }
    None
}

/// 設定ファイルの読み直し・書けなかったことを反映し、つなげる読み込みを始め・止め、状態の写しを作る。
pub fn settle(app: &AppHandle, session: &mut Session) -> Snapshot {
    let state = app.state::<AppState>();
    if state.settings_reloaded.swap(false, Ordering::Relaxed) {
        session.apply_settings_from_file();
    }
    for error in std::mem::take(&mut *state.settings_errors.lock().unwrap()) {
        session.notice(&error, 8000);
    }
    crate::combine::follow_up(app, session);
    let snapshot = session.snapshot();
    crate::menu::sync(app, &snapshot);
    snapshot
}

/// 裏で状態が変わったことを画面に知らせる。
pub fn publish(app: &AppHandle, session: &mut Session) {
    let snapshot = settle(app, session);
    let _ = app.emit("session", snapshot);
}

/// 画面の操作を行う。CSV を読むことがあるので裏の糸で動かし、画面を止めない。
#[tauri::command]
pub async fn act(action: Action, app: AppHandle) -> Result<ActResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let mut session = state.session.lock().unwrap();
        let row = apply(&mut session, action);
        ActResult { snapshot: settle(&app, &mut session), row }
    })
    .await
    .map_err(|e| e.to_string())
}

/// 鍵が今の表と同じならその表。違えば（表が替わった）エラー。
fn view_of(state: &AppState, key: &str) -> Result<SharedView, String> {
    let view = state.session.lock().unwrap().current_view().ok_or("表がありません")?;
    if view_key(&view) != key {
        return Err("表が替わりました".into());
    }
    Ok(view)
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Tile {
    /// 行×列の順のセルの文字列
    cells: Vec<String>,
    /// 行×列の順のセルの印（1: その行にもともとない列、2: 上の行から変化した）
    flags: Vec<u8>,
    /// 列ごとの「数値の列か」（右寄せにする）
    numeric: Vec<bool>,
    /// 行ごとの行番号の欄の文字
    row_labels: Vec<String>,
    /// 行ごとの背景色と文字色（色がなければ None）
    row_colors: Vec<Option<(String, String)>>,
    /// 行ごとの「補助 CSV の行か」
    aux_rows: Vec<bool>,
    /// 行ごとの行番号の欄のツールチップ（補助の行だけ）
    row_tooltips: Vec<Option<String>>,
}

/// 表示上の範囲のセル（タイル）。
#[tauri::command]
pub async fn get_tile(
    key: String,
    row: usize,
    rows: usize,
    column: usize,
    columns: usize,
    state: State<'_, AppState>,
) -> Result<Tile, String> {
    let view = view_of(&state, &key)?;
    tauri::async_runtime::spawn_blocking(move || {
        let view = view.read().unwrap();
        let rows = row.min(view.row_count())..(row + rows).min(view.row_count());
        let columns = column.min(view.column_count())..(column + columns).min(view.column_count());
        view.ensure_numeric(columns.clone()); // はじめて出す列は、右寄せにするかを並列に調べておく
        let size = rows.len() * columns.len();
        let (mut cells, mut flags) = (Vec::with_capacity(size), Vec::with_capacity(size));
        for r in rows.clone() {
            for c in columns.clone() {
                cells.push(view.cell_text(r, c).to_owned());
                flags.push(u8::from(view.is_absent(r, c)) | (u8::from(view.is_changed_cell(r, c)) << 1));
            }
        }
        Tile {
            cells,
            flags,
            numeric: columns.map(|c| view.is_numeric(c)).collect(),
            row_labels: rows.clone().map(|r| view.row_label(r)).collect(),
            row_colors: rows
                .clone()
                .map(|r| view.row_colors(r).map(|(bg, fg)| (bg.to_owned(), fg.to_owned())))
                .collect(),
            aux_rows: rows.clone().map(|r| view.is_aux_row(r)).collect(),
            row_tooltips: rows.map(|r| view.row_tooltip(r)).collect(),
        }
    })
    .await
    .map_err(|e| e.to_string())
}

/// 列ごとの、先頭の行でいちばん幅を取りそうな文字列（画面で幅を測って列幅を決める）。
#[tauri::command]
pub async fn column_samples(key: String, state: State<'_, AppState>) -> Result<Vec<String>, String> {
    let view = view_of(&state, &key)?;
    let view = view.read().unwrap();
    Ok((0..view.column_count()).map(|c| view.widest_sample(c, WIDTH_SAMPLE_ROWS).to_owned()).collect())
}

/// 選んだ範囲（[上, 下, 左, 右] の並び）を、Excel に貼れるタブ区切りでクリップボードに入れる。
/// 入れた行と列の数を返す。
#[tauri::command]
pub async fn copy_region(
    key: String,
    ranges: Vec<[usize; 4]>,
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let view = view_of(&state, &key)?;
    let ranges: Vec<CellRange> =
        ranges.into_iter().map(|[top, bottom, left, right]| CellRange { top, bottom, left, right }).collect();
    let text = tauri::async_runtime::spawn_blocking(move || view.read().unwrap().selected_tsv(&ranges))
        .await
        .map_err(|e| e.to_string())?;
    app.clipboard().write_text(text).map_err(|e| e.to_string())
}

/// 同じ名前で中身の違う列セットがあれば true（上書きしてよいか聞く）。
#[tauri::command]
pub fn set_name_conflicts(name: String, state: State<AppState>) -> bool {
    state.session.lock().unwrap().set_name_conflicts(&name)
}

/// 全部つなげた表で、表示上の行がどのファイルの何行目か（ステータスバーの右に出す）。
#[tauri::command]
pub fn location(row: usize, state: State<AppState>) -> String {
    state.session.lock().unwrap().location(row)
}

/// 列見出しの右クリックのメニューを出す（選んだ項目は "menu" で画面に知らせる）。
#[tauri::command]
pub fn popup_header_menu(column: usize, window: tauri::Window, state: State<AppState>) -> Result<(), String> {
    let items = state.session.lock().unwrap().header_menu(column);
    crate::menu::popup(&window, &items).map_err(|e| e.to_string())
}

/// セルの右クリックのメニューを出す。rows は色をつける表示上の行（右クリックした行か、選んだ行全部）。
#[tauri::command]
pub fn popup_cell_menu(
    rows: Vec<usize>,
    on_cell: bool,
    has_selection: bool,
    window: tauri::Window,
    state: State<AppState>,
) -> Result<(), String> {
    let items = state.session.lock().unwrap().cell_menu(&rows, on_cell, has_selection);
    crate::menu::popup(&window, &items).map_err(|e| e.to_string())
}

/// 設定ファイルを Windows で関連付けたアプリ（メモ帳など）で開く。
#[tauri::command]
pub fn open_settings_file(state: State<AppState>) -> Result<(), String> {
    let path = state.session.lock().unwrap().settings.path.clone();
    std::process::Command::new("explorer").arg(&path).spawn().map(|_| ()).map_err(|e| e.to_string())
}

/// テーマを変えて設定に書く（メニューの印と窓の色も合わせる）。
#[tauri::command]
pub async fn set_theme(theme: String, app: AppHandle) -> Result<(), String> {
    let theme = Theme::from_key(&theme).ok_or("知らないテーマです")?;
    crate::menu::choose_theme(&app, theme);
    Ok(())
}

/// 表の文字サイズ（pt）を設定に書く。0 なら標準。
#[tauri::command]
pub async fn set_font_size(size: i64, state: State<'_, AppState>) -> Result<(), String> {
    state.session.lock().unwrap().settings.set_font_size(size);
    Ok(())
}

/// 画面からの記録（計測用）。環境変数 CSV_VIEWER_LOG があればそのファイルに足し、なければ標準出力に出す。
#[tauri::command]
pub fn log(message: String) {
    use std::io::Write;
    match std::env::var_os("CSV_VIEWER_LOG") {
        Some(path) => {
            if let Ok(mut file) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
                let _ = writeln!(file, "{message}");
            }
        }
        None => println!("{message}"),
    }
}

#[tauri::command]
pub async fn quit(app: AppHandle) {
    crate::window::save_geometry(&app);
    app.exit(0);
}

/// メニューバーを開く（key はメニューの頭文字。空なら最初のメニューを選ぶだけ）。
/// 表（WebView）が Alt のキーを受け取ってしまうので、窓に Alt を押したことを知らせ直す。
#[tauri::command]
pub fn open_menu(key: String, window: tauri::WebviewWindow) {
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::SetFocus;
        use windows_sys::Win32::UI::WindowsAndMessaging::{PostMessageW, SC_KEYMENU, WM_SYSCOMMAND};
        if let Ok(hwnd) = window.hwnd() {
            let letter = key.chars().next().map(|c| c.to_ascii_lowercase() as isize).unwrap_or(0);
            // SAFETY: この窓の HWND に、窓の手続きが受け取るメッセージを送るだけ。
            unsafe {
                SetFocus(hwnd.0 as _);
                PostMessageW(hwnd.0 as _, WM_SYSCOMMAND, SC_KEYMENU as usize, letter);
            }
        }
    }
}
