// リリース版では、起動したときにコンソールの窓を出さない。
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! CSV ビューア（Rust 版）。表のデータは Rust に置き、画面には見えている辺りのセルだけを渡す。

mod commands;
mod menu;
mod window;

use std::collections::HashMap;
use std::sync::{Arc, Mutex};

use csv_viewer_core::column_names::ColumnNames;
use csv_viewer_core::settings::AppSettings;
use csv_viewer_core::view::TableView;
use csv_viewer_core::Table;
use tauri::Manager;

/// アプリ全体の状態。
pub struct AppState {
    pub settings: Mutex<AppSettings>,
    pub names: Mutex<ColumnNames>,
    pub tables: Mutex<HashMap<u32, Arc<TableView<Table>>>>,
    pub next_id: Mutex<u32>,
    /// 最大化する前の窓の位置と大きさ（閉じるときに設定へ書く）
    pub normal_geometry: Mutex<Option<csv_viewer_core::settings::WindowGeometry>>,
    pub menu: Mutex<Option<menu::MenuHandles>>,
}

impl AppState {
    fn new() -> Self {
        let settings = AppSettings::open_default();
        let names = ColumnNames::new(settings.column_names().to_vec());
        Self {
            settings: Mutex::new(settings),
            names: Mutex::new(names),
            tables: Mutex::new(HashMap::new()),
            next_id: Mutex::new(0),
            normal_geometry: Mutex::new(None),
            menu: Mutex::new(None),
        }
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_clipboard_manager::init())
        .manage(AppState::new())
        .setup(|app| {
            let state = app.state::<AppState>();
            let theme = state.settings.lock().unwrap().values().theme;
            let handles = menu::build(app.handle(), theme)?;
            *state.menu.lock().unwrap() = Some(handles);
            let main = app.get_webview_window("main").expect("main の窓");
            window::restore(&main, &state);
            window::apply_theme(&main, theme);
            main.show()?;
            let _ = main.set_focus();
            Ok(())
        })
        .on_menu_event(menu::on_event)
        .on_window_event(window::on_event)
        .invoke_handler(tauri::generate_handler![
            commands::startup,
            commands::open_file,
            commands::close_table,
            commands::get_tile,
            commands::column_samples,
            commands::copy_region,
            commands::set_theme,
            commands::set_font_size,
            commands::log,
            commands::quit,
            commands::open_menu,
        ])
        .run(tauri::generate_context!())
        .expect("起動できませんでした");
}
