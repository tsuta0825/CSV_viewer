// リリース版では、起動したときにコンソールの窓を出さない。
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! CSV ビューア（Rust 版）。表のデータと画面の状態（Session）は Rust に置き、
//! 画面には状態の写し（Snapshot）と、見えている辺りのセルだけを渡す。

mod combine;
mod crash;
mod commands;
mod dialogs;
mod menu;
mod window;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use csv_viewer_core::sync::Locked;
use csv_viewer_core::session::Session;
use csv_viewer_core::settings::{AppSettings, WindowGeometry};
use tauri::Manager;

/// アプリ全体の状態。
pub struct AppState {
    pub session: Mutex<Session>,
    /// 裏でつなげている読み込みを止める印（つなげていなければ None）
    pub combine_cancel: Mutex<Option<Arc<AtomicBool>>>,
    /// 設定ファイルが外で変わっていて読み直した（次の操作のあとで画面に反映する）
    pub settings_reloaded: Arc<AtomicBool>,
    /// 設定ファイルに書けなかった理由（次の操作のあとでステータスバーに出す）
    pub settings_errors: Arc<Mutex<Vec<String>>>,
    /// 最大化する前の窓の位置と大きさ（閉じるときに設定へ書く）
    pub normal_geometry: Mutex<Option<WindowGeometry>>,
    pub menu: Mutex<Option<menu::MenuHandles>>,
}

impl AppState {
    fn new() -> Self {
        let settings_reloaded = Arc::new(AtomicBool::new(false));
        let settings_errors = Arc::new(Mutex::new(Vec::new()));
        let mut settings = AppSettings::open_default();
        let reloaded = settings_reloaded.clone();
        settings.on_reloaded = Some(Box::new(move || reloaded.store(true, Ordering::Relaxed)));
        let errors = settings_errors.clone();
        settings.on_error = Some(Box::new(move |text| errors.locked().push(text)));
        Self {
            session: Mutex::new(Session::new(settings)),
            combine_cancel: Mutex::new(None),
            settings_reloaded,
            settings_errors,
            normal_geometry: Mutex::new(None),
            menu: Mutex::new(None),
        }
    }
}

fn main() {
    crash::install();
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_clipboard_manager::init())
        .manage(AppState::new())
        .setup(|app| {
            let state = app.state::<AppState>();
            let main = app.get_webview_window("main").expect("main の窓");
            let theme = {
                let mut session = state.session.locked();
                session.settings.on_conflict = Some(window::conflict_asker(&main));
                session.settings.values().theme
            };
            let handles = menu::build(app.handle(), theme)?;
            *state.menu.locked() = Some(handles);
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
            commands::act,
            commands::get_tile,
            commands::column_samples,
            commands::copy_region,
            commands::location,
            commands::set_name_conflicts,
            commands::popup_header_menu,
            commands::popup_cell_menu,
            commands::open_settings_file,
            commands::set_theme,
            commands::set_font_size,
            commands::log,
            commands::quit,
            commands::open_menu,
            dialogs::dialog_data,
            dialogs::change_rates,
            dialogs::import_sets,
            dialogs::merge_imported_sets,
            dialogs::export_sets,
            dialogs::load_c_names,
            dialogs::import_names,
            dialogs::export_names,
            dialogs::check_input,
            dialogs::is_dir,
        ])
        .run(tauri::generate_context!())
        .expect("起動できませんでした");
}
