//! メニューバーと右クリックのメニュー。項目名の「\t」の後ろはショートカットの表示だけで、キーは画面（React）で受ける
//! （同じ働きのキーが複数あるものもあるので、Python 版と同じく一か所で受ける）。
//!
//! 項目を選ぶと、テーマのほかは "menu" で項目の id を画面に知らせ、画面が act を呼ぶ。
//! 印（チェック）と押せるかどうかは、操作のたびに Snapshot に合わせる（sync）。

use csv_viewer_core::sync::Locked;
use csv_viewer_core::session::{MenuEntry, Snapshot};
use csv_viewer_core::settings::Theme;
use tauri::image::Image;
use tauri::menu::{
    CheckMenuItem, IconMenuItem, IsMenuItem, Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu,
};
use tauri::{AppHandle, Emitter, Manager, Window, Wry};

use crate::AppState;

const THEMES: [(Theme, &str, &str); 3] = [
    (Theme::Auto, "theme_auto", "自動（Windows の設定に合わせる）"),
    (Theme::Light, "theme_light", "ライト"),
    (Theme::Dark, "theme_dark", "ダーク"),
];

/// あとで印を付け直すメニューの項目。
pub struct MenuHandles {
    themes: Vec<(Theme, CheckMenuItem<Wry>)>,
    reload: MenuItem<Wry>,
    columns: MenuItem<Wry>,
    change_filter: CheckMenuItem<Wry>,
    change_highlight: CheckMenuItem<Wry>,
    aux: CheckMenuItem<Wry>,
    combined: CheckMenuItem<Wry>,
    only_priority: CheckMenuItem<Wry>,
    set_menu: Submenu<Wry>,
    clear_colors: MenuItem<Wry>,
    color_filter: MenuItem<Wry>,
    color_filter_off: MenuItem<Wry>,
    clear_pattern: MenuItem<Wry>,
    /// 列セットのメニューに今出しているもの（名前・キー・印）。変わったときだけ作り直す
    shown_sets: Option<(bool, Vec<(String, String, bool)>)>,
}

pub fn build(app: &AppHandle, theme: Theme) -> tauri::Result<MenuHandles> {
    let item = |id: &str, text: &str| MenuItem::with_id(app, id, text, true, None::<&str>);
    let check = |id: &str, text: &str| CheckMenuItem::with_id(app, id, text, true, false, None::<&str>);
    let separator = || PredefinedMenuItem::separator(app);

    let reload = item("reload", "再読み込み\tF5")?;
    let file = Submenu::with_items(
        app,
        "ファイル(&F)",
        true,
        &[&item("open", "フォルダを開く…\tCtrl+O")?, &reload, &separator()?, &item("quit", "終了\tCtrl+Q")?],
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
    let change_filter = check("change_filter", "変化した行だけ\tCtrl+D")?;
    let change_highlight = check("change_highlight", "変化したセルを強調\tCtrl+Shift+D")?;
    let aux = check("aux", "補助 CSV を差し込む\tCtrl+R")?;
    let combined = check("combined", "全部つなげて表示\tCtrl+Shift+A")?;
    let view = Submenu::with_items(
        app,
        "表示(&V)",
        true,
        &[
            &item("zoom_in", "文字を大きく\tCtrl++")?,
            &item("zoom_out", "文字を小さく\tCtrl+-")?,
            &item("zoom_reset", "文字サイズを標準に戻す（9 pt）")?,
            &separator()?,
            &item("focus_filter", "列名フィルタ\tCtrl+F")?,
            &change_filter,
            &change_highlight,
            &item("edit_exclude", "除外リストの編集…")?,
            &aux,
            &combined,
            &separator()?,
            &item("focus_jump", "番号へ移動\tCtrl+G")?,
            &item("next_tab", "次のタブ\tCtrl+Tab")?,
            &item("prev_tab", "前のタブ\tCtrl+Shift+Tab")?,
            &separator()?,
            &theme_menu,
        ],
    )?;

    let columns = item("edit_columns", "列の並び…")?;
    let only_priority = check("only_priority", "列セットの列だけ\tCtrl+E")?;
    let set_menu = Submenu::with_id(app, "column_sets", "列セット", true)?;
    let column = Submenu::with_items(
        app,
        "列(&C)",
        true,
        &[
            &columns,
            &only_priority,
            &set_menu,
            &item("save_set", "今の並びを列セットに保存…")?,
            &item("manage_sets", "列セットの管理…")?,
        ],
    )?;

    let clear_colors = item("clear_colors", "このタブの手動の色をすべて外す")?;
    let clear_pattern = item("clear_pattern", "試験パターンの色を外す")?;
    let color_filter = item("color_filter", "色で絞り込む…")?;
    let color_filter_off = item("color_filter_off", "色の絞り込みをやめる")?;
    let color = Submenu::with_items(
        app,
        "行の色(&R)",
        true,
        &[
            &item("color_rules", "色のルール…")?,
            &clear_colors,
            &separator()?,
            &item("import_pattern", "試験パターン取り込み…")?, &clear_pattern,
            &separator()?,
            &color_filter,
            &color_filter_off,
        ],
    )?;

    let settings = Submenu::with_items(
        app,
        "設定(&S)",
        true,
        &[
            &item("settings", "設定…\tCtrl+,")?,
            &separator()?,
            &item("open_settings_file", "設定ファイルを開く")?,
            &item("reload_settings_file", "設定ファイルを読み直す")?,
        ],
    )?;

    let help = Submenu::with_items(app, "ヘルプ(&H)", true, &[&item("shortcuts", "操作とショートカットの一覧\tF1")?])?;

    let menu = Menu::with_items(app, &[&file, &view, &column, &color, &settings, &help])?;
    app.set_menu(menu)?;
    Ok(MenuHandles {
        themes,
        reload,
        columns,
        change_filter,
        change_highlight,
        aux,
        combined,
        only_priority,
        set_menu,
        clear_colors,
        color_filter,
        color_filter_off,
        clear_pattern,
        shown_sets: None,
    })
}

/// 印と押せるかどうかを今の状態に合わせる。
pub fn sync(app: &AppHandle, snapshot: &Snapshot) {
    let state = app.state::<AppState>();
    let mut guard = state.menu.locked();
    let Some(handles) = guard.as_mut() else { return };
    let _ = handles.reload.set_enabled(snapshot.folder.is_some());
    let _ = handles.columns.set_enabled(snapshot.table.is_some());
    let _ = handles.change_filter.set_checked(snapshot.change_filter);
    let _ = handles.change_highlight.set_checked(snapshot.change_highlight);
    let _ = handles.aux.set_checked(snapshot.aux_on);
    let _ = handles.aux.set_enabled(snapshot.aux_enabled);
    let _ = handles.combined.set_checked(snapshot.combined_on);
    let _ = handles.combined.set_enabled(snapshot.combined_enabled);
    let _ = handles.only_priority.set_checked(snapshot.only_priority);
    let _ = handles.only_priority.set_enabled(snapshot.only_priority_enabled);
    let has_table = snapshot.table.is_some();
    let _ = handles.clear_colors.set_enabled(has_table && snapshot.table.as_ref().is_some_and(|t| t.has_manual_colors));
    let _ = handles.clear_pattern.set_enabled(snapshot.has_pattern);
    let _ = handles.color_filter.set_enabled(has_table);
    let _ = handles.color_filter_off.set_enabled(snapshot.table.as_ref().is_some_and(|t| t.color_filter_on));

    let sets: Vec<(String, String, bool)> =
        snapshot.column_sets.iter().map(|s| (s.name.clone(), s.key.clone(), s.checked)).collect();
    let shown = (snapshot.has_priority, sets);
    if handles.shown_sets.as_ref() != Some(&shown) {
        let _ = rebuild_set_menu(app, &handles.set_menu, &shown);
        handles.shown_sets = Some(shown);
    }
}

/// 「列」→「列セット」の中身。今の並びと同じセットに印を付ける。
fn rebuild_set_menu(
    app: &AppHandle,
    menu: &Submenu<Wry>,
    (has_priority, sets): &(bool, Vec<(String, String, bool)>),
) -> tauri::Result<()> {
    for item in menu.items()? {
        menu.remove(&item)?;
    }
    menu.append(&CheckMenuItem::with_id(app, "set_none", "優先列なし\tCtrl+0", true, !has_priority, None::<&str>)?)?;
    if !sets.is_empty() {
        menu.append(&PredefinedMenuItem::separator(app)?)?;
    }
    for (i, (name, key, checked)) in sets.iter().enumerate() {
        // & はメニューの頭文字の印になるので重ねる
        let mut text = name.replace('&', "&&");
        if !key.is_empty() {
            text += &format!("\t{key}");
        }
        menu.append(&CheckMenuItem::with_id(app, format!("set_{i}"), text, true, *checked, None::<&str>)?)?;
    }
    Ok(())
}

/// 色の見本（メニューの項目の頭に付ける）。
fn color_icon(color: &str) -> Option<Image<'static>> {
    let hex = color.strip_prefix('#')?;
    let value = u32::from_str_radix(hex, 16).ok().filter(|_| hex.len() == 6)?;
    let [_, r, g, b] = value.to_be_bytes();
    const SIZE: u32 = 16;
    let mut rgba = Vec::with_capacity((SIZE * SIZE * 4) as usize);
    for y in 0..SIZE {
        for x in 0..SIZE {
            // 縁は灰色にして、白に近い色も見えるようにする
            let edge = x == 0 || y == 0 || x == SIZE - 1 || y == SIZE - 1;
            rgba.extend_from_slice(&if edge { [128, 128, 128, 255] } else { [r, g, b, 255] });
        }
    }
    Some(Image::new_owned(rgba, SIZE, SIZE))
}

/// 右クリックのメニューを出す（選んだ項目は on_event から "menu" で画面に知らせる）。
pub fn popup(window: &Window, entries: &[MenuEntry]) -> tauri::Result<()> {
    if entries.is_empty() {
        return Ok(());
    }
    let app = window.app_handle();
    let last_color = app.state::<AppState>().session.locked().last_row_color().map(str::to_owned);
    let mut items: Vec<Box<dyn IsMenuItem<Wry>>> = vec![];
    for (i, entry) in entries.iter().enumerate() {
        match entry {
            MenuEntry::Separator => items.push(Box::new(PredefinedMenuItem::separator(app)?)),
            MenuEntry::Item { id, text, enabled } => {
                // 押せない説明の項目は id がないので、重ならない id を付ける
                let id = if id.is_empty() { format!("ctx_note_{i}") } else { id.clone() };
                if id == "ctx_color_last" {
                    let icon = last_color.as_deref().and_then(color_icon);
                    items.push(Box::new(IconMenuItem::with_id(app, id, text, *enabled, icon, None::<&str>)?));
                } else {
                    items.push(Box::new(MenuItem::with_id(app, id, text, *enabled, None::<&str>)?));
                }
            }
        }
    }
    let refs: Vec<&dyn IsMenuItem<Wry>> = items.iter().map(|i| i.as_ref()).collect();
    let menu = Menu::with_items(app, &refs)?;
    window.popup_menu(&menu)
}

/// テーマを選ぶ。設定に書き、メニューの印・窓の色・画面に知らせる。
pub fn choose_theme(app: &AppHandle, theme: Theme) {
    let state = app.state::<AppState>();
    state.session.locked().settings.set_theme(theme);
    if let Some(handles) = state.menu.locked().as_ref() {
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
    let id = event.id().as_ref().to_owned();
    if let Some((theme, _, _)) = THEMES.iter().find(|(_, key, _)| *key == id) {
        // 設定ファイルが外で変わっていたら聞くことがあるので、メニューの糸を止めないよう裏で
        let (app, theme) = (app.clone(), *theme);
        std::thread::spawn(move || choose_theme(&app, theme));
        return;
    }
    // ほかの項目は画面で処理する
    let _ = app.emit("menu", id);
}
