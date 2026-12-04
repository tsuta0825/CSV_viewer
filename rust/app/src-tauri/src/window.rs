//! 窓の位置と大きさを設定に覚えて戻す。テーマを窓に反映する。
//!
//! 設定の位置と大きさは Python 版（Qt の geometry）と同じく、枠を除いた中身の部分の論理座標。

use csv_viewer_core::settings::{Theme, WindowGeometry};
use tauri::{AppHandle, LogicalSize, Manager, PhysicalPosition, Runtime, WebviewWindow, Window, WindowEvent};

use crate::AppState;

/// 保存した位置と大きさに戻す。どの画面にも入らない位置なら、初期の大きさのまま。
pub fn restore<R: Runtime>(window: &WebviewWindow<R>, state: &AppState) {
    let Some(geometry) = state.session.lock().unwrap().settings.values().window else {
        return;
    };
    let scale = window.scale_factor().unwrap_or(1.0);
    let (x, y) = ((geometry.x as f64 * scale) as i32, (geometry.y as f64 * scale) as i32);
    let (width, height) = ((geometry.width as f64 * scale) as i32, (geometry.height as f64 * scale) as i32);
    let visible = window.available_monitors().unwrap_or_default().iter().any(|monitor| {
        let area = monitor.work_area();
        let (left, top) = (area.position.x, area.position.y);
        let (right, bottom) = (left + area.size.width as i32, top + area.size.height as i32);
        x < right && x + width > left && y < bottom && y + height > top
    });
    if !visible || geometry.width <= 0 || geometry.height <= 0 {
        return;
    }
    let _ = window.set_size(LogicalSize::new(geometry.width as f64, geometry.height as f64));
    // set_position は枠を含めた位置なので、枠の分だけずらす
    let (outer, inner) = (window.outer_position(), window.inner_position());
    let (dx, dy) = match (outer, inner) {
        (Ok(outer), Ok(inner)) => (inner.x - outer.x, inner.y - outer.y),
        _ => (0, 0),
    };
    let _ = window.set_position(PhysicalPosition::new(x - dx, y - dy));
    *state.normal_geometry.lock().unwrap() = Some(WindowGeometry { maximized: false, ..geometry });
    if geometry.maximized {
        let _ = window.maximize();
    }
}

/// 今の（最大化していない）位置と大きさ。最大化・最小化しているときは None。
fn normal_geometry<R: Runtime>(window: &Window<R>) -> Option<WindowGeometry> {
    if window.is_maximized().unwrap_or(false) || window.is_minimized().unwrap_or(false) {
        return None;
    }
    let scale = window.scale_factor().ok()?;
    let position = window.inner_position().ok()?.to_logical::<f64>(scale);
    let size = window.inner_size().ok()?.to_logical::<f64>(scale);
    Some(WindowGeometry {
        x: position.x.round() as i64,
        y: position.y.round() as i64,
        width: size.width.round() as i64,
        height: size.height.round() as i64,
        maximized: false,
    })
}

/// 位置と大きさを設定に書く。
pub fn save_geometry<R: Runtime>(app: &AppHandle<R>) {
    let Some(window) = app.get_webview_window("main").map(|w| w.as_ref().window()) else {
        return;
    };
    let state = app.state::<AppState>();
    let maximized = window.is_maximized().unwrap_or(false);
    let normal = normal_geometry(&window).or(*state.normal_geometry.lock().unwrap());
    if let Some(geometry) = normal {
        state.session.lock().unwrap().settings.set_window(Some(WindowGeometry { maximized, ..geometry }));
    }
}

pub fn on_event<R: Runtime>(window: &Window<R>, event: &WindowEvent) {
    match event {
        WindowEvent::Moved(_) | WindowEvent::Resized(_) => {
            if let Some(geometry) = normal_geometry(window) {
                *window.state::<AppState>().normal_geometry.lock().unwrap() = Some(geometry);
            }
        }
        WindowEvent::CloseRequested { .. } => save_geometry(window.app_handle()),
        _ => {}
    }
}

/// 窓（題名の欄・メニュー・WebView）の明るさを合わせる。自動なら Windows の設定に従う。
pub fn apply_theme<R: Runtime>(window: &WebviewWindow<R>, theme: Theme) {
    let _ = window.set_theme(match theme {
        Theme::Auto => None,
        Theme::Light => Some(tauri::Theme::Light),
        Theme::Dark => Some(tauri::Theme::Dark),
    });
}

/// 設定ファイルが外で変わっていたら、どちらを使うか聞く（読み直すなら true）。どの糸からでも呼べる。
pub fn conflict_asker<R: Runtime>(window: &WebviewWindow<R>) -> Box<dyn FnMut() -> bool + Send> {
    let hwnd = window.hwnd().map(|h| h.0 as isize).unwrap_or(0);
    Box::new(move || ask_conflict(hwnd))
}

#[cfg(windows)]
fn ask_conflict(hwnd: isize) -> bool {
    use windows_sys::Win32::UI::WindowsAndMessaging::{MessageBoxW, IDYES, MB_ICONQUESTION, MB_YESNO};
    let file_name = csv_viewer_core::settings::default_settings_path()
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    let text = format!(
        "設定ファイル {file_name} が、アプリの外で変更されています。
どちらを使いますか？

         はい: 読み直す（手で直した内容を使う）
いいえ: 上書きする（アプリの内容で保存する）"
    );
    let wide = |s: &str| s.encode_utf16().chain(Some(0)).collect::<Vec<u16>>();
    let (text, title) = (wide(&text), wide("設定ファイル"));
    // SAFETY: 0 で終わる UTF-16 の文字列を渡し、返るまで持っておく。
    unsafe { MessageBoxW(hwnd as _, text.as_ptr(), title.as_ptr(), MB_YESNO | MB_ICONQUESTION) == IDYES }
}

#[cfg(not(windows))]
fn ask_conflict(_hwnd: isize) -> bool {
    false
}
