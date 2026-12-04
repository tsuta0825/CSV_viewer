// リリース版では、起動したときにコンソールの窓を出さない。
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! 試作: CSV を開いて、見えている辺りのセルだけを画面に渡す。

use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::Instant;

use csv_viewer_core::table::to_tsv;
use csv_viewer_core::{load_csv, Grid, Table};
use serde::Serialize;
use tauri::State;
use tauri_plugin_clipboard_manager::ClipboardExt;

struct Opened {
    table: Table,
    /// 列ごとの「上の行から変わったか」の印。
    changes: Vec<Vec<u8>>,
}

#[derive(Default)]
struct AppState {
    tables: Mutex<HashMap<u32, Arc<Opened>>>,
    next_id: Mutex<u32>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct OpenResult {
    id: u32,
    path: String,
    row_count: usize,
    columns: Vec<String>,
    japanese: Vec<String>,
    numeric: Vec<bool>,
    encoding: String,
    warnings: Vec<String>,
    load_ms: f64,
    change_ms: f64,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Tile {
    /// 行×列の順のセルの文字列。
    cells: Vec<String>,
    /// 行×列の順の「上の行から変わったか」の印。
    changed: Vec<u8>,
}

/// 日本語名の CSV（列名,日本語名）を、今のフォルダとその上のフォルダから探して読む。
fn load_names() -> HashMap<String, String> {
    let mut names = HashMap::new();
    let mut dir = std::env::current_dir().ok();
    while let Some(current) = dir {
        let path = current.join("csv_viewer_names.csv");
        if path.is_file() {
            let result = load_csv(&path);
            for row in 0..result.table.row_count() {
                if result.table.column_count() >= 2 {
                    names
                        .entry(result.table.cell(row, 0).to_owned())
                        .or_insert_with(|| result.table.cell(row, 1).to_owned());
                }
            }
            break;
        }
        dir = current.parent().map(Path::to_path_buf);
    }
    names
}

fn is_number(text: &str) -> bool {
    let value = text.trim().replace(',', "");
    !value.is_empty() && value.parse::<f64>().is_ok() && value.bytes().any(|b| b.is_ascii_digit())
}

#[tauri::command]
fn open_file(path: String, state: State<AppState>) -> Result<OpenResult, String> {
    let start = Instant::now();
    let result = load_csv(Path::new(&path));
    let load_ms = start.elapsed().as_secs_f64() * 1000.0;
    let table = result.table;

    let start = Instant::now();
    let changes = (0..table.column_count()).map(|c| table.changed_flags(c)).collect();
    let change_ms = start.elapsed().as_secs_f64() * 1000.0;

    let names = load_names();
    let japanese = table.columns.iter().map(|c| names.get(c).cloned().unwrap_or_default()).collect();
    let numeric = (0..table.column_count())
        .map(|c| {
            let mut seen = false;
            for row in 0..table.row_count().min(200) {
                let cell = table.cell(row, c);
                if cell.trim().is_empty() {
                    continue;
                }
                seen = true;
                if !is_number(cell) {
                    return false;
                }
            }
            seen
        })
        .collect();

    let id = {
        let mut next = state.next_id.lock().unwrap();
        *next += 1;
        *next
    };
    let opened = OpenResult {
        id,
        path: path.clone(),
        row_count: table.row_count(),
        columns: table.columns.clone(),
        japanese,
        numeric,
        encoding: result.encoding,
        warnings: result.warnings,
        load_ms,
        change_ms,
    };
    state.tables.lock().unwrap().insert(id, Arc::new(Opened { table, changes }));
    Ok(opened)
}

#[tauri::command]
fn get_tile(
    id: u32,
    row: usize,
    rows: usize,
    column: usize,
    columns: usize,
    state: State<AppState>,
) -> Result<Tile, String> {
    let opened = state.tables.lock().unwrap().get(&id).cloned().ok_or("表がありません")?;
    let table = &opened.table;
    let row_end = (row + rows).min(table.row_count());
    let column_end = (column + columns).min(table.column_count());
    let mut cells = Vec::with_capacity((row_end - row) * (column_end - column));
    let mut changed = Vec::with_capacity(cells.capacity());
    for r in row..row_end {
        for c in column..column_end {
            cells.push(table.cell(r, c).to_owned());
            changed.push(opened.changes[c][r]);
        }
    }
    Ok(Tile { cells, changed })
}

/// 範囲のセルを、Excel に貼れるタブ区切りでクリップボードに入れる。
#[tauri::command]
fn copy_region(
    id: u32,
    row: usize,
    rows: usize,
    column: usize,
    columns: usize,
    app: tauri::AppHandle,
    state: State<AppState>,
) -> Result<usize, String> {
    let opened = state.tables.lock().unwrap().get(&id).cloned().ok_or("表がありません")?;
    let table = &opened.table;
    let row_end = (row + rows).min(table.row_count());
    let column_end = (column + columns).min(table.column_count());
    let text = to_tsv((row..row_end).map(|r| (column..column_end).map(move |c| table.cell(r, c))));
    app.clipboard().write_text(text).map_err(|e| e.to_string())?;
    Ok((row_end - row) * (column_end - column))
}

/// 起動したときの引数（試作: 開くファイルと、計測モードの印）。
#[tauri::command]
fn startup_args() -> Vec<String> {
    std::env::args().skip(1).collect()
}

/// 画面からの記録（計測用）。環境変数 CSV_VIEWER_LOG があればそのファイルに足し、なければ標準出力に出す。
#[tauri::command]
fn log(message: String) {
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
fn quit(app: tauri::AppHandle) {
    app.exit(0);
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_clipboard_manager::init())
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![open_file, get_tile, copy_region, startup_args, log, quit])
        .run(tauri::generate_context!())
        .expect("起動できませんでした");
}
