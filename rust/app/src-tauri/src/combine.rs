//! 「全部つなげて表示」の読み込み。裏の糸で読んでつなげ、進み具合と終わりを画面に知らせる。

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use csv_viewer_core::combined::load_and_combine;
use csv_viewer_core::session::Session;
use csv_viewer_core::view::Data;
use serde::Serialize;
use std::sync::Mutex;
use tauri::{AppHandle, Emitter, Manager};

use crate::AppState;

#[derive(Clone, Serialize)]
struct Progress {
    done: usize,
    total: usize,
}

/// 操作のあとに呼ぶ。つなげる依頼があれば裏で始め、つなげるのをやめていれば裏の読み込みを止める。
pub fn follow_up(app: &AppHandle, session: &mut Session) {
    let state = app.state::<AppState>();
    let mut cancel = state.combine_cancel.lock().unwrap();
    if let Some(items) = session.take_combine_request() {
        if let Some(old) = cancel.take() {
            old.store(true, Ordering::Relaxed);
        }
        let flag = Arc::new(AtomicBool::new(false));
        *cancel = Some(flag.clone());
        let app = app.clone();
        std::thread::spawn(move || run(app, items, flag));
    } else if !session.combining() {
        if let Some(old) = cancel.take() {
            old.store(true, Ordering::Relaxed);
        }
    }
}

fn run(app: AppHandle, items: csv_viewer_core::session::CombineItems, cancelled: Arc<AtomicBool>) {
    let last = Mutex::new(Instant::now() - Duration::from_secs(1));
    let progress = |done: usize, total: usize| {
        // 知らせすぎないよう、0.1 秒ごとと最後だけ
        let mut last = last.lock().unwrap();
        if done == total || last.elapsed() >= Duration::from_millis(100) {
            *last = Instant::now();
            let _ = app.emit("combine-progress", Progress { done, total });
        }
    };
    let table = load_and_combine(items, &progress, &cancelled).map(Arc::new);
    let state = app.state::<AppState>();
    let built = table.map(|table| {
        let recipe = state.session.lock().unwrap().recipe();
        let view = recipe.build(Data::Combined(table.clone()));
        (table, view)
    });
    let mut session = state.session.lock().unwrap();
    // 止めた読み込み（新しく開き直した・オフにした）の結果は捨てる
    if cancelled.load(Ordering::Relaxed) {
        return;
    }
    state.combine_cancel.lock().unwrap().take();
    session.finish_combine(built);
    crate::commands::publish(&app, &mut session);
}
