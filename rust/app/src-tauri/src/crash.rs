//! 想定外のエラー（panic）を記録して知らせる。
//!
//! 配布版はコンソールを出さないので、そのままでは何が起きたかがどこにも残らない。
//! 設定ファイルと同じ場所の csv_viewer_error.log に書き足し、メッセージで知らせる。
//! 鍵は壊れた印を無視して開ける（csv_viewer_core::sync）ので、エラーのあとも続けて使える。

use std::io::Write;
use std::panic::PanicHookInfo;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};

const LOG_FILE_NAME: &str = "csv_viewer_error.log";

/// 記録の置き場所（設定ファイルと同じフォルダ）。
pub fn log_path() -> PathBuf {
    csv_viewer_core::settings::default_settings_path().with_file_name(LOG_FILE_NAME)
}

/// 起動したときに 1 回呼ぶ。
pub fn install() {
    let default_hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        default_hook(info); // 開発中はコンソールにも出す
        let message = describe(info);
        let path = log_path();
        let thread = std::thread::current();
        let entry = format!("[{}] 糸 {}: {message}\n", now(), thread.name().unwrap_or("(名前なし)"));
        let written = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&path)
            .and_then(|mut file| file.write_all(entry.as_bytes()))
            .is_ok();
        notify(&message, written.then_some(path), thread.name() == Some("main"));
    }));
}

/// 裏の作業（spawn_blocking）が失敗したときの、画面に返す文。
pub fn task_error(error: tauri::Error) -> String {
    match error {
        tauri::Error::JoinError(e) if e.is_panic() => {
            format!("予期しないエラーが起きました（記録: {}）", log_path().display())
        }
        e => e.to_string(),
    }
}

/// エラーの文と、起きた場所（ソースのファイルと行）。
fn describe(info: &PanicHookInfo) -> String {
    let payload = info.payload();
    let text = payload
        .downcast_ref::<&str>()
        .copied()
        .or_else(|| payload.downcast_ref::<String>().map(String::as_str))
        .unwrap_or("(内容なし)");
    match info.location() {
        Some(at) => format!("{text}（{}:{}）", at.file(), at.line()),
        None => text.to_owned(),
    }
}

#[cfg(windows)]
fn now() -> String {
    use windows_sys::Win32::System::SystemInformation::GetLocalTime;
    // SAFETY: 受け取る構造体を渡すだけ。
    let t = unsafe {
        let mut t = std::mem::zeroed();
        GetLocalTime(&mut t);
        t
    };
    format!("{}-{:02}-{:02} {:02}:{:02}:{:02}", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond)
}

#[cfg(not(windows))]
fn now() -> String {
    let secs = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    format!("{secs}")
}

/// メッセージで知らせる（何度も出ないよう、起動してから最初の 1 回だけ）。
///
/// メッセージの窓は別の糸で出す。エラーの起きた糸で出すと、窓が開いている間に画面からの
/// 呼び出しが同じ糸で動き、かけたままの鍵を待って固まることがあるため。
/// 主の糸のエラーはこのあとアプリが終わることがあるので、閉じるまで待つ。
fn notify(message: &str, log: Option<PathBuf>, wait: bool) {
    static SHOWN: AtomicBool = AtomicBool::new(false);
    if SHOWN.swap(true, Ordering::Relaxed) {
        return;
    }
    let log = match log {
        Some(path) => format!("記録: {}", path.display()),
        None => "（記録のファイルに書けませんでした）".to_owned(),
    };
    let text = format!(
        "予期しないエラーが起きたため、今の操作は途中で止まりました。\n\
         続けて使えますが、表示がおかしいときはアプリを開き直してください。\n\n\
         内容: {message}\n{log}"
    );
    let shown = std::thread::Builder::new().name("panic-message".into()).spawn(move || show(&text));
    if let (true, Ok(handle)) = (wait, shown) {
        let _ = handle.join();
    }
}

#[cfg(windows)]
fn show(text: &str) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        MessageBoxW, MB_ICONERROR, MB_OK, MB_SETFOREGROUND, MB_TOPMOST,
    };
    let wide = |s: &str| s.encode_utf16().chain(Some(0)).collect::<Vec<u16>>();
    let (text, title) = (wide(text), wide("CSV ビューア"));
    // SAFETY: 0 で終わる UTF-16 の文字列を渡し、返るまで持っておく。
    unsafe {
        MessageBoxW(std::ptr::null_mut(), text.as_ptr(), title.as_ptr(), MB_OK | MB_ICONERROR | MB_TOPMOST | MB_SETFOREGROUND);
    }
}

#[cfg(not(windows))]
fn show(_text: &str) {}
