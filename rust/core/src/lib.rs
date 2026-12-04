//! CSV ビューアの中身（画面に関係しない部分）。
//!
//! 画面（Tauri と React）からは、ここの関数だけを呼ぶ。Python 版の `loader.py`・`table_data.py` などに当たる。

pub mod loader;
pub mod table;

pub use loader::{load_csv, LoadResult};
pub use table::Table;
