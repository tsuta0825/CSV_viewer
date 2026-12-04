//! メニューバー。項目名の「\t」の後ろはショートカットの表示だけで、キーは画面（React）で受ける
//! （同じ働きのキーが複数あるものもあるので、Python 版と同じく一か所で受ける）。

use csv_viewer_core::settings::Theme;
use tauri::menu::{CheckMenuItem, Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu};
use tauri::{AppHandle, Emitter, Manager, Wry};

use crate::AppState;

const THEMES: [(Theme, &str, &str); 3] = [
    (Theme::Auto, "theme_auto", "自動（Windows の設定に合わせる）"),
    (Theme::Light, "theme_light", "ライト"),
    (Theme::Dark, "theme_dark", "ダーク"),
];

/// あとで印を付け直すメニューの項目。
pub struct MenuHandles {
    themes: Vec<(Theme, CheckMenuItem<Wry>)>,
}

pub fn build(app: &AppHandle, theme: Theme) -> tauri::Result<MenuHandles> {
    let item = |id: &str, text: &str| MenuItem::with_id(app, id, text, true, None::<&str>);
    let separator = || PredefinedMenuItem::separator(app);

    let file = Submenu::with_items(
        app,
        "ファイル(&F)",
        true,
        &[&item("open", "ファイルを開く…\tCtrl+O")?, &separator()?, &item("quit", "終了\tCtrl+Q")?],
    )?;

    let themes = THEMES
        .iter()
        .map(|(value, id, text)| {
            CheckMenuItem::with_id(app, *id, *text, true, *value == theme, None::<&str>).map(|item| (*value, item))
        })
        .collect::<tauri::Result<Vec<_>>>()?;
    let theme_menu = Submenu::with_id(app, "theme", "テーマ", true)?;
    for (_, item) in &themes {
        theme_menu.append(item)?;
    }
    let view = Submenu::with_items(
        app,
        "表示(&V)",
        true,
        &[
            &item("zoom_in", "文字を大きく\tCtrl++")?,
            &item("zoom_out", "文字を小さく\tCtrl+-")?,
            &item("zoom_reset", "文字サイズを標準に戻す（9 pt）")?,
            &separator()?,
            &theme_menu,
        ],
    )?;

    let menu = Menu::with_items(app, &[&file, &view])?;
    app.set_menu(menu)?;
    Ok(MenuHandles { themes })
}

/// テーマを選ぶ。設定に書き、メニューの印・窓の色・画面に知らせる。
pub fn choose_theme(app: &AppHandle, theme: Theme) {
    let state = app.state::<AppState>();
    state.settings.lock().unwrap().set_theme(theme);
    if let Some(handles) = state.menu.lock().unwrap().as_ref() {
        for (value, item) in &handles.themes {
            let _ = item.set_checked(*value == theme);
        }
    }
    if let Some(window) = app.get_webview_window("main") {
        crate::window::apply_theme(&window, theme);
    }
    let _ = app.emit("theme", theme.key());
}

pub fn on_event(app: &AppHandle, event: MenuEvent) {
    let id = event.id().as_ref();
    if let Some((theme, _, _)) = THEMES.iter().find(|(_, key, _)| *key == id) {
        choose_theme(app, *theme);
        return;
    }
    // ほかの項目は画面で処理する
    let _ = app.emit("menu", id);
}
