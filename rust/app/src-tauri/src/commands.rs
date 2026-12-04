//! 画面（React）から呼ぶコマンド。

use std::path::Path;
use std::sync::Arc;
use std::time::Instant;

use csv_viewer_core::loader::delimiter_name;
use csv_viewer_core::settings::{Theme, MAX_FONT_SIZE, MIN_FONT_SIZE};
use csv_viewer_core::table::duplicate_name_warning;
use csv_viewer_core::view::TableView;
use csv_viewer_core::{load_csv, Grid, Table};
use serde::Serialize;
use tauri::{AppHandle, State};
use tauri_plugin_clipboard_manager::ClipboardExt;

use crate::AppState;

/// 列幅を決めるときに見る先頭の行数（Python 版の WIDTH_SAMPLE_ROWS）。
const WIDTH_SAMPLE_ROWS: usize = 50;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StartupInfo {
    /// 起動したときの引数（開くファイルと、計測モードの印）
    args: Vec<String>,
    theme: &'static str,
    /// 表の文字サイズ（pt）。None なら標準
    font_size: Option<u32>,
    min_font_size: u32,
    max_font_size: u32,
    /// 設定を読んだときに困ったこと（なければ空）
    problem: String,
    settings_path: String,
}

#[tauri::command]
pub fn startup(state: State<AppState>) -> StartupInfo {
    let settings = state.settings.lock().unwrap();
    StartupInfo {
        args: std::env::args().skip(1).collect(),
        theme: settings.values().theme.key(),
        font_size: settings.values().font_size,
        min_font_size: MIN_FONT_SIZE,
        max_font_size: MAX_FONT_SIZE,
        problem: settings.problem.clone(),
        settings_path: settings.path.display().to_string(),
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ColumnInfo {
    /// 画面に出す列名（前後に空白があれば引用符で囲む）
    name: String,
    /// 日本語名（なければ空）
    japanese: String,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OpenResult {
    id: u32,
    path: String,
    file_name: String,
    row_count: usize,
    columns: Vec<ColumnInfo>,
    fixed_count: usize,
    /// 日本語名の一覧があるか（あれば見出しを 2 段にする）
    has_names: bool,
    encoding: String,
    delimiter: String,
    warnings: Vec<String>,
    load_ms: f64,
}

fn table_of(state: &AppState, id: u32) -> Result<Arc<TableView<Table>>, String> {
    state.tables.lock().unwrap().get(&id).cloned().ok_or_else(|| "表がありません".to_owned())
}

/// CSV を読み、表示の準備をする。読み込みは裏の糸で行い、画面を止めない。
#[tauri::command]
pub async fn open_file(path: String, state: State<'_, AppState>) -> Result<OpenResult, String> {
    let (priority, rules) = {
        let settings = state.settings.lock().unwrap();
        (settings.values().priority.clone(), settings.values().color_rules.clone())
    };
    let start = Instant::now();
    let file = path.clone();
    let (view, encoding, delimiter, mut warnings) = tauri::async_runtime::spawn_blocking(move || {
        let result = load_csv(Path::new(&file));
        let view = TableView::new(result.table, &priority, &rules);
        (view, result.encoding, result.delimiter, result.warnings)
    })
    .await
    .map_err(|e| e.to_string())?;
    let load_ms = start.elapsed().as_secs_f64() * 1000.0;
    warnings.extend(duplicate_name_warning(view.data.columns()));

    let names = state.names.lock().unwrap();
    let columns = (0..view.column_count())
        .map(|c| {
            let (japanese, name) = view.header(c, &names);
            ColumnInfo { name, japanese }
        })
        .collect();
    let id = {
        let mut next = state.next_id.lock().unwrap();
        *next += 1;
        *next
    };
    let result = OpenResult {
        id,
        file_name: Path::new(&path).file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default(),
        path,
        row_count: view.row_count(),
        columns,
        fixed_count: view.fixed_column_count(),
        has_names: !names.is_empty(),
        encoding,
        delimiter: delimiter_name(delimiter),
        warnings,
        load_ms,
    };
    state.tables.lock().unwrap().insert(id, Arc::new(view));
    Ok(result)
}

/// 表を閉じてメモリを返す。
#[tauri::command]
pub fn close_table(id: u32, state: State<AppState>) {
    state.tables.lock().unwrap().remove(&id);
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Tile {
    /// 行×列の順のセルの文字列
    cells: Vec<String>,
    /// 列ごとの「数値の列か」（右寄せにする）
    numeric: Vec<bool>,
    /// 行ごとの行番号の欄の文字
    row_labels: Vec<String>,
    /// 行ごとの背景色と文字色（色がなければ None）
    row_colors: Vec<Option<(String, String)>>,
}

/// 表示上の範囲のセル（タイル）。
#[tauri::command]
pub async fn get_tile(
    id: u32,
    row: usize,
    rows: usize,
    column: usize,
    columns: usize,
    state: State<'_, AppState>,
) -> Result<Tile, String> {
    let view = table_of(&state, id)?;
    tauri::async_runtime::spawn_blocking(move || {
        let (rows, columns) = view.clamp(row..row + rows, column..column + columns);
        let mut cells = Vec::with_capacity(rows.len() * columns.len());
        for r in rows.clone() {
            for c in columns.clone() {
                cells.push(view.cell_text(r, c).to_owned());
            }
        }
        Tile {
            cells,
            numeric: columns.map(|c| view.is_numeric(c)).collect(),
            row_labels: rows.clone().map(|r| view.row_label(r)).collect(),
            row_colors: rows
                .map(|r| view.row_color(r).map(|bg| (bg.to_owned(), view.row_text_color(r).unwrap_or("").to_owned())))
                .collect(),
        }
    })
    .await
    .map_err(|e| e.to_string())
}

/// 列ごとの、先頭の行でいちばん幅を取りそうな文字列（画面で幅を測って列幅を決める）。
#[tauri::command]
pub async fn column_samples(id: u32, state: State<'_, AppState>) -> Result<Vec<String>, String> {
    let view = table_of(&state, id)?;
    Ok((0..view.column_count()).map(|c| view.widest_sample(c, WIDTH_SAMPLE_ROWS).to_owned()).collect())
}

/// 範囲のセルを、Excel に貼れるタブ区切りでクリップボードに入れる。入れたセルの数を返す。
#[tauri::command]
pub async fn copy_region(
    id: u32,
    row: usize,
    rows: usize,
    column: usize,
    columns: usize,
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<usize, String> {
    let view = table_of(&state, id)?;
    let (rows, columns) = view.clamp(row..row + rows, column..column + columns);
    let count = rows.len() * columns.len();
    let text = tauri::async_runtime::spawn_blocking(move || view.tsv(rows, columns)).await.map_err(|e| e.to_string())?;
    app.clipboard().write_text(text).map_err(|e| e.to_string())?;
    Ok(count)
}

/// テーマを変えて設定に書く（メニューの印と窓の色も合わせる）。
#[tauri::command]
pub fn set_theme(theme: String, app: AppHandle) -> Result<(), String> {
    let theme = Theme::from_key(&theme).ok_or("知らないテーマです")?;
    crate::menu::choose_theme(&app, theme);
    Ok(())
}

/// 表の文字サイズ（pt）を設定に書く。0 なら標準。
#[tauri::command]
pub fn set_font_size(size: i64, state: State<AppState>) {
    state.settings.lock().unwrap().set_font_size(size);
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
pub fn quit(app: AppHandle) {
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
