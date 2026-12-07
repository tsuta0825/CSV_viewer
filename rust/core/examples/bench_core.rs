//! Rust 版の中身（画面なし）の速さを測る。Python 版の bench_core.py（タグ python-final）と同じ手順。
//!
//!     cargo run --release -p csv_viewer_core --example bench_core -- [フォルダ] [--repeat 3]
//!
//! 1 件ごとに {"name": ..., "seconds": [...]} を 1 行の JSON で出す。
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicBool;
use std::time::Instant;

use csv_viewer_core::coloring::{evaluate_rules, ColorRule, Condition};
use csv_viewer_core::combined::load_and_combine;
use csv_viewer_core::loader::{discover_files, DEFAULT_FILE_PATTERN};
use csv_viewer_core::{load_csv, Grid, Table};

fn measure<M, R>(name: &str, repeat: usize, mut prepare: impl FnMut() -> M, mut run: impl FnMut(M) -> R) {
    let mut seconds = Vec::new();
    for _ in 0..repeat {
        let material = prepare();
        let start = Instant::now();
        let result = run(material);
        seconds.push(start.elapsed().as_secs_f64());
        drop(result); // 片付けの時間は入れない（Python も参照が残る）
    }
    println!("{}", serde_json::json!({ "name": name, "seconds": seconds }));
}

fn table(path: &Path) -> Table {
    load_csv(path).table
}

fn changed<G: Grid>(t: &G) -> Vec<usize> {
    let columns = t.compared_columns(std::iter::empty::<&str>());
    t.row_order(Some(&columns))
}

fn main() {
    let mut folder = PathBuf::from("samples");
    let mut repeat = 3;
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        if arg == "--repeat" {
            repeat = args.next().and_then(|n| n.parse().ok()).unwrap_or(3);
        } else {
            folder = PathBuf::from(arg);
        }
    }
    let rules = vec![
        ColorRule {
            name: "キャンセル".into(),
            color: "#ffd54f".into(),
            conditions: vec![Condition::new("status", "equals", "キャンセル", "")],
            enabled: true,
            match_any: false,
        },
        ColorRule {
            name: "多い".into(),
            color: "#8e2430".into(),
            conditions: vec![Condition::new("qty", "ge", "40", "")],
            enabled: true,
            match_any: false,
        },
    ];
    let big = folder.join("OC_100.csv");
    for name in ["OC_100.csv", "OC_8.csv", "OC_1.csv"] {
        let path = folder.join(name);
        measure(&format!("読み込み {name}"), repeat, || (), |_| table(&path));
    }
    measure("変化した行だけ OC_100.csv", repeat, || table(&big), |t| changed(&t));
    measure(
        "変化したセルの印 OC_100.csv",
        repeat,
        || table(&big),
        |t| (0..t.column_count()).map(|c| t.changed_flags(c)).collect::<Vec<_>>(),
    );
    measure(
        "数値の列か OC_100.csv（全列）",
        repeat,
        || table(&big),
        |t| (0..t.column_count()).map(|c| t.is_numeric(c)).collect::<Vec<_>>(),
    );
    measure("色のルール OC_100.csv", repeat, || table(&big), |t| evaluate_rules(&t, &rules));

    let entries = discover_files(&folder, DEFAULT_FILE_PATTERN);
    let never = AtomicBool::new(false);
    let items = || entries.iter().map(|e| (e.clone(), None)).collect::<Vec<_>>();
    measure(
        &format!("全部つなげる（{} ファイルを読んで）", entries.len()),
        repeat,
        items,
        |items| load_and_combine(items, &|_, _| {}, &never),
    );
    let combined = load_and_combine(items(), &|_, _| {}, &never).expect("つなげた表");
    measure("変化した行だけ（つなげた表）", repeat, || (), |_| changed(&combined));
    measure("色のルール（つなげた表）", 1, || (), |_| evaluate_rules(&combined, &rules));
}
