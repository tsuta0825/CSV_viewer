//! CSV ビューアの中身（画面に関係しない部分）。
//!
//! 画面（Tauri と React）からは、ここの関数だけを呼ぶ。Python 版と同じ結果になるようにする。

mod cp932;
pub mod coloring;
pub mod loader;
pub mod pycsv;
mod pyunicode;
pub mod table;
pub mod text;

pub use loader::{load_csv, LoadResult};
pub use table::Table;
