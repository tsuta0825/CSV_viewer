//! 画面の中のダイアログ（列の並び・列セットの管理・除外リストの編集・色のルール・設定）に渡すものと、
//! ダイアログから使うファイルの読み書き・入力の確かめ。
//!
//! ダイアログの中で変えたものは OK を押すまで画面が持ち、OK で act（SetColumnSets など）に送る。

use std::collections::HashMap;
use std::path::Path;

use csv_viewer_core::sync::Locked;
use csv_viewer_core::aux_csv::{check_aux_file_name, AuxSettings};
use csv_viewer_core::coloring::{ColorRule, OPERATORS};
use csv_viewer_core::column_names::{diff_counts, load_c_source, load_names_csv, save_names_csv, CSourceSpec, Entry};
use csv_viewer_core::column_sets::{
    conflicting_names, export_text, merge_sets, parse_import_text, ColumnSet, EXCLUDE_FORMAT, EXPORT_FORMAT,
};
use csv_viewer_core::loader::check_file_pattern;
use csv_viewer_core::pattern_import::{check_cell, PatternSettings};
use csv_viewer_core::table::FIXED_COLUMN_COUNT;
use serde::Serialize;
use tauri::{AppHandle, Manager};

use crate::AppState;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Operator {
    op: &'static str,
    label: &'static str,
    values: usize,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DialogData {
    /// 今の表の列名（固定列を含む。表がなければ空）
    columns: Vec<String>,
    fixed_count: usize,
    /// 今の表のファイル名（除外リストの変化率の説明に使う）
    file_name: String,
    /// 出てくる列名の日本語名（日本語名のある列だけ）
    japanese: HashMap<String, String>,
    has_names: bool,
    priority: Vec<String>,
    column_sets: Vec<ColumnSet>,
    exclude_sets: Vec<ColumnSet>,
    active_exclude_set: String,
    color_rules: Vec<ColorRule>,
    operators: Vec<Operator>,
    /// インポート／エクスポートで最初に出すフォルダ
    sets_file_folder: String,
    last_folder: String,
    // ---- 設定画面 ----
    c_source_file: String,
    c_source_spec: CSourceSpec,
    names: Vec<Entry>,
    file_pattern: String,
    aux: AuxSettings,
    pattern: PatternSettings,
    /// 今のフォルダの補助 CSV の列名（見つからなければ None。設定画面のときだけ探す）
    aux_columns: Option<Vec<String>>,
}

/// ダイアログを開くときの中身。settings なら補助 CSV も読んで列名を探す。
#[tauri::command]
pub async fn dialog_data(settings: bool, app: AppHandle) -> Result<DialogData, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let mut session = state.session.locked();
        let aux_columns = if settings { session.aux_columns_for_settings() } else { None };
        let columns = session.current_columns();
        let values = session.settings.values().clone();
        let mut japanese = HashMap::new();
        {
            let names = session.names();
            let mut note = |name: &String| {
                let text = names.lookup(name);
                if !text.is_empty() {
                    japanese.entry(name.clone()).or_insert_with(|| text.to_owned());
                }
            };
            columns.iter().for_each(&mut note);
            values.priority.iter().for_each(&mut note);
            for set in values.column_sets.iter().chain(&values.exclude_sets) {
                set.columns.iter().for_each(&mut note);
            }
            for rule in &values.color_rules {
                rule.conditions.iter().for_each(|c| note(&c.column));
            }
        }
        DialogData {
            fixed_count: FIXED_COLUMN_COUNT.min(columns.len()),
            columns,
            file_name: session.current_file_name(),
            japanese,
            has_names: !session.names().is_empty(),
            priority: values.priority,
            column_sets: values.column_sets,
            exclude_sets: values.exclude_sets,
            active_exclude_set: values.active_exclude_set,
            color_rules: values.color_rules,
            operators: OPERATORS.iter().map(|&(op, label, values)| Operator { op, label, values }).collect(),
            sets_file_folder: values.sets_file_folder,
            last_folder: values.last_folder,
            c_source_file: values.c_source_file,
            c_source_spec: values.c_source_spec,
            names: session.settings.column_names().to_vec(),
            file_pattern: values.file_pattern,
            aux: values.aux,
            pattern: values.pattern,
            aux_columns,
        }
    })
    .await
    .map_err(|e| e.to_string())
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RateRow {
    /// 表の何列目か（0 始まり）
    index: usize,
    name: String,
    /// 上の行から値が変わった割合（0〜1）
    rate: f64,
}

/// 今の表の列ごとの変化率（固定列を除く）。初めは計算に時間がかかるので裏で動かす。
#[tauri::command]
pub async fn change_rates(app: AppHandle) -> Result<Vec<RateRow>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let rates = state.session.locked().change_rates();
        rates
            .into_iter()
            .enumerate()
            .map(|(i, (name, rate))| RateRow { index: FIXED_COLUMN_COUNT + i, name, rate })
            .collect()
    })
    .await
    .map_err(|e| e.to_string())
}

/// UTF-8（BOM があってもよい）のテキストファイルを読む。
fn read_utf8(path: &Path) -> Result<String, String> {
    let data = std::fs::read(path).map_err(|e| e.to_string())?;
    let data = data.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(&data);
    String::from_utf8(data.to_vec()).map_err(|_| "UTF-8 のテキストとして読めません".into())
}

fn sets_format(kind: &str) -> (&'static str, &'static str) {
    if kind == "exclude" {
        (EXCLUDE_FORMAT, "除外リスト")
    } else {
        (EXPORT_FORMAT, "列セット")
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ImportedSets {
    sets: Vec<ColumnSet>,
    /// 今の一覧と同じ名前のもの
    conflicts: Vec<String>,
}

/// 列セット（kind = "column"）か除外リスト（"exclude"）のファイルを読む。
#[tauri::command]
pub fn import_sets(path: String, kind: String, existing: Vec<ColumnSet>) -> Result<ImportedSets, String> {
    let (format, label) = sets_format(&kind);
    let sets = parse_import_text(&read_utf8(Path::new(&path))?, format, label)?;
    let conflicts = conflicting_names(&existing, &sets);
    Ok(ImportedSets { sets, conflicts })
}

/// 取り込んだものを足す（同じ名前は overwrite なら上書き、でなければ別の名前で末尾に）。
#[tauri::command]
pub fn merge_imported_sets(existing: Vec<ColumnSet>, incoming: Vec<ColumnSet>, overwrite: bool) -> Vec<ColumnSet> {
    merge_sets(&existing, &incoming, overwrite)
}

#[tauri::command]
pub fn export_sets(path: String, kind: String, sets: Vec<ColumnSet>) -> Result<(), String> {
    let (format, _) = sets_format(&kind);
    std::fs::write(path, export_text(&sets, format)).map_err(|e| e.to_string())
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LoadedNames {
    entries: Vec<Entry>,
    added: usize,
    changed: usize,
    removed: usize,
}

fn loaded(old: &[Entry], entries: Vec<Entry>) -> LoadedNames {
    let (added, changed, removed) = diff_counts(old, &entries);
    LoadedNames { entries, added, changed, removed }
}

/// C のソースから日本語名を取る（old と比べた件数も返す）。
#[tauri::command]
pub fn load_c_names(path: String, spec: CSourceSpec, old: Vec<Entry>) -> Result<LoadedNames, String> {
    Ok(loaded(&old, load_c_source(Path::new(&path), &spec)?))
}

#[tauri::command]
pub fn import_names(path: String, old: Vec<Entry>) -> Result<LoadedNames, String> {
    Ok(loaded(&old, load_names_csv(Path::new(&path))?))
}

#[tauri::command]
pub fn export_names(path: String, entries: Vec<Entry>) -> Result<(), String> {
    save_names_csv(Path::new(&path), &entries).map_err(|e| e.to_string())
}

/// 入力がおかしければ理由（kind: filePattern / auxFileName / cell）。
#[tauri::command]
pub fn check_input(kind: String, text: String) -> Option<String> {
    match kind.as_str() {
        "filePattern" => check_file_pattern(&text),
        "auxFileName" => check_aux_file_name(&text),
        "cell" => check_cell(&text),
        _ => None,
    }
}

/// フォルダがあれば true（ファイルの選択で最初に出す場所に使う）。
#[tauri::command]
pub fn is_dir(path: String) -> bool {
    !path.is_empty() && Path::new(&path).is_dir()
}
