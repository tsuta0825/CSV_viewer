//! 読み込みの時間を測る: cargo run --release --example load_time -- <CSV>...
use std::time::Instant;

use csv_viewer_core::Grid;

fn main() {
    for path in std::env::args().skip(1) {
        let start = Instant::now();
        let result = csv_viewer_core::load_csv(path.as_ref());
        let loaded = start.elapsed();
        let start = Instant::now();
        let changed: usize = (3..result.table.column_count())
            .map(|c| result.table.changed_flags(c).iter().filter(|&&f| f == 1).count())
            .sum();
        println!(
            "{path}: {} 行 × {} 列, {}, 読み込み {:.3}s, 変化 {:.3}s ({changed} セル), 警告 {:?}",
            result.table.row_count(),
            result.table.column_count(),
            result.encoding,
            loaded.as_secs_f64(),
            start.elapsed().as_secs_f64(),
            result.warnings
        );
    }
}
