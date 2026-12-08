//! CSV ビューアの中身（画面に関係しない部分）。
//!
//! 画面（Tauri と React）からは、ここの関数だけを呼ぶ。Python 版と同じ結果になるようにする。

mod cp932;
pub mod aux_csv;
pub mod coloring;
pub mod combined;
pub mod column_names;
pub mod column_sets;
pub mod loader;
pub mod pattern_import;
pub mod pycsv;
pub mod session;
pub mod settings;
pub mod sync;
mod pyunicode;
pub mod table;
pub mod text;
pub mod view;

pub use loader::{load_csv, LoadResult};
pub use table::{Grid, Table};
