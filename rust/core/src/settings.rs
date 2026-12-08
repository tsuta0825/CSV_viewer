//! アプリの設定の保存と読み込み。Python 版の settings.py に当たる。
//!
//! TOML ファイル（csv_viewer.toml）に保存する。列の日本語名は件数が多いので、
//! 隣の csv_viewer_names.csv（BOM 付き UTF-8）に分けて置く。置き場所は exe と同じフォルダ。
//! そこに書き込めないときは %APPDATA%\csv_viewer\ に置く。
//!
//! - 設定を変えるたびにファイル全体を書き直す。説明のコメントは毎回付け直す（手で書いたコメントは残らない）。
//! - 書く前に、読み込んだ後に外でファイルが変わっていないかを確かめ、変わっていれば on_conflict で聞く。
//! - 読めない TOML は .broken に名前を変えて残し、標準の設定で始める（problem に理由）。
//!
//! Python 版との違い:
//! - [files] cache_limit_mb（メモリの上限）はなくした。前のファイルにあっても無視する。
//! - [display] theme（auto / light / dark）を足した。
//! - 前の csv_viewer.ini からの移し替えはしない（Python 版で移し終わっている）。

use std::path::{Path, PathBuf};

use serde_json::Value as Json;
use toml::{Table as TomlTable, Value as Toml};

use crate::aux_csv::{check_aux_file_name, AuxSettings, DEFAULT_ROW_PREFIX};
use crate::coloring::{operator_label, ColorRule, Condition, OPERATORS};
use crate::column_names::{
    load_names_csv, save_names_csv, CSourceSpec, Entry, DEFAULT_ARRAY_NAME, DEFAULT_COLUMN_FIELD,
    DEFAULT_JAPANESE_FIELD, DEFAULT_STRUCT_TYPE,
};
use crate::column_sets::{sets_from_value, ColumnSet};
use crate::loader::{check_file_pattern, DEFAULT_FILE_PATTERN};
use crate::pattern_import::{check_cell, value_key_text, PatternSettings, SpecialColumn, DEFAULT_PATTERN_COLOR};
use crate::text::{py_repr_float, py_strip};

pub const APPLICATION: &str = "csv_viewer";
pub const SETTINGS_FILE_NAME: &str = "csv_viewer.toml";
pub const NAMES_FILE_NAME: &str = "csv_viewer_names.csv";
pub const MIN_FONT_SIZE: u32 = 6;
pub const MAX_FONT_SIZE: u32 = 32;
const DEFAULT_RULE_COLOR: &str = "#ffd54f";

/// 画面の明るさ。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Theme {
    /// Windows の設定に合わせる
    #[default]
    Auto,
    Light,
    Dark,
}

impl Theme {
    pub fn key(self) -> &'static str {
        match self {
            Theme::Auto => "auto",
            Theme::Light => "light",
            Theme::Dark => "dark",
        }
    }

    pub fn from_key(key: &str) -> Option<Self> {
        [Theme::Auto, Theme::Light, Theme::Dark].into_iter().find(|t| t.key() == key)
    }
}

/// ウィンドウの位置と大きさ（最大化する前の大きさ）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WindowGeometry {
    pub x: i64,
    pub y: i64,
    pub width: i64,
    pub height: i64,
    pub maximized: bool,
}

/// すべての設定の値。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SettingsValues {
    /// 表の文字サイズ（pt）。None なら OS の標準
    pub font_size: Option<u32>,
    pub combine_files: bool,
    pub theme: Theme,
    pub file_pattern: String,
    pub priority: Vec<String>,
    pub column_sets: Vec<ColumnSet>,
    pub active_exclude_set: String,
    pub exclude_sets: Vec<ColumnSet>,
    pub color_rules: Vec<ColorRule>,
    pub aux: AuxSettings,
    pub pattern: PatternSettings,
    pub c_source_file: String,
    pub c_source_spec: CSourceSpec,
    pub window: Option<WindowGeometry>,
    pub last_folder: String,
    pub sets_file_folder: String,
}

impl Default for SettingsValues {
    fn default() -> Self {
        Self {
            font_size: None,
            combine_files: false,
            theme: Theme::Auto,
            file_pattern: DEFAULT_FILE_PATTERN.into(),
            priority: vec![],
            column_sets: vec![],
            active_exclude_set: String::new(),
            exclude_sets: vec![],
            color_rules: vec![],
            aux: AuxSettings::default(),
            pattern: PatternSettings::default(),
            c_source_file: String::new(),
            c_source_spec: CSourceSpec::default(),
            window: None,
            last_folder: String::new(),
            sets_file_folder: String::new(),
        }
    }
}

fn is_writable_dir(folder: &Path) -> bool {
    let probe = folder.join(".csv_viewer_write_test");
    std::fs::write(&probe, b"").and_then(|_| std::fs::remove_file(&probe)).is_ok()
}

/// canonicalize が付ける頭の `\\?\` を外す（`\\?\C:\…` → `C:\…`。画面に出すときに見やすいように）。
/// ネットワークの場所（`\\?\UNC\…`）はそのまま。
fn without_verbatim_prefix(path: PathBuf) -> PathBuf {
    match path.to_str().and_then(|s| s.strip_prefix(r"\\?\")) {
        Some(rest) if rest.as_bytes().get(1) == Some(&b':') => PathBuf::from(rest),
        _ => path,
    }
}

/// 設定ファイルの場所。exe と同じフォルダに書けなければ %APPDATA%\csv_viewer\。
pub fn default_settings_path() -> PathBuf {
    let base = std::env::current_exe()
        .ok()
        .and_then(|exe| exe.canonicalize().ok())
        .map(without_verbatim_prefix)
        .and_then(|exe| exe.parent().map(Path::to_owned))
        .unwrap_or_else(|| PathBuf::from("."));
    let path = base.join(SETTINGS_FILE_NAME);
    let writable = match std::fs::metadata(&path) {
        Ok(meta) => !meta.permissions().readonly(),
        Err(_) => is_writable_dir(&base),
    };
    if writable {
        return path;
    }
    let home = std::env::var_os("APPDATA").map(PathBuf::from).or_else(|| std::env::var_os("USERPROFILE").map(PathBuf::from));
    let fallback = home.unwrap_or_else(|| PathBuf::from(".")).join(APPLICATION);
    let _ = std::fs::create_dir_all(&fallback);
    fallback.join(SETTINGS_FILE_NAME)
}

// ---- 読み込み ----

fn is_color(text: &str) -> bool {
    text.len() == 7 && text.starts_with('#') && text[1..].bytes().all(|b| b.is_ascii_hexdigit())
}

fn text_of(value: Option<&Toml>) -> Option<&str> {
    value.and_then(Toml::as_str)
}

fn text(table: &TomlTable, key: &str) -> String {
    text_of(table.get(key)).unwrap_or_default().to_owned()
}

fn int(table: &TomlTable, key: &str) -> Option<i64> {
    table.get(key).and_then(Toml::as_integer)
}

fn names(value: Option<&Toml>) -> Vec<String> {
    match value {
        Some(Toml::Array(items)) => items.iter().filter_map(|v| v.as_str().map(str::to_owned)).collect(),
        _ => vec![],
    }
}

fn sub_table<'a>(table: &'a TomlTable, key: &str) -> Option<&'a TomlTable> {
    table.get(key).and_then(Toml::as_table)
}

fn tables(value: Option<&Toml>) -> Vec<&TomlTable> {
    match value {
        Some(Toml::Array(items)) => items.iter().filter_map(Toml::as_table).collect(),
        _ => vec![],
    }
}

fn to_json(value: &Toml) -> Json {
    match value {
        Toml::String(s) => Json::String(s.clone()),
        Toml::Integer(n) => Json::from(*n),
        Toml::Float(f) => serde_json::Number::from_f64(*f).map(Json::Number).unwrap_or(Json::Null),
        Toml::Boolean(b) => Json::Bool(*b),
        Toml::Datetime(d) => Json::String(d.to_string()),
        Toml::Array(items) => Json::Array(items.iter().map(to_json).collect()),
        Toml::Table(table) => Json::Object(table.iter().map(|(k, v)| (k.clone(), to_json(v))).collect()),
    }
}

/// Python の str(値)（TOML の値として）。
fn py_str(value: &Toml) -> String {
    match value {
        Toml::String(s) => s.clone(),
        Toml::Integer(n) => n.to_string(),
        Toml::Float(f) => py_repr_float(*f),
        Toml::Boolean(b) => if *b { "True" } else { "False" }.into(),
        other => other.to_string(),
    }
}

/// Python の bool(値)。
fn truthy(value: &Toml) -> bool {
    match value {
        Toml::String(s) => !s.is_empty(),
        Toml::Integer(n) => *n != 0,
        Toml::Float(f) => *f != 0.0,
        Toml::Boolean(b) => *b,
        Toml::Datetime(_) => true,
        Toml::Array(items) => !items.is_empty(),
        Toml::Table(table) => !table.is_empty(),
    }
}

fn sets_from_toml(value: Option<&Toml>) -> Vec<ColumnSet> {
    let entries: Vec<Json> = tables(value).into_iter().map(|t| to_json(&Toml::Table(t.clone()))).collect();
    sets_from_value(&Json::Array(entries))
}

/// [[color_rules]] から読む。条件の演算子は test（なければ op）。知らない演算子の条件は捨てる。
fn rules_from_toml(value: Option<&Toml>) -> Vec<ColorRule> {
    let mut rules = Vec::new();
    for entry in tables(value) {
        let mut conditions = Vec::new();
        for c in tables(entry.get("conditions")) {
            let op = c.get("test").or_else(|| c.get("op")).map(py_str).unwrap_or_default();
            if operator_label(&op).is_none() {
                continue;
            }
            let field = |key: &str| c.get(key).map(py_str).unwrap_or_default();
            conditions.push(Condition { column: field("column"), op, value: field("value"), value2: field("value2") });
        }
        let name = entry.get("name").map(py_str).unwrap_or_default();
        rules.push(ColorRule {
            name: if name.is_empty() { "ルール".into() } else { name },
            color: entry.get("color").map(py_str).unwrap_or_else(|| DEFAULT_RULE_COLOR.into()),
            conditions,
            enabled: entry.get("enabled").is_none_or(truthy),
            match_any: entry.get("match").map(py_str).is_some_and(|m| m == "any"),
        });
    }
    rules
}

/// 画面で作ったルールを、保存して読み直したときと同じ形にする（名前が空なら「ルール」、知らない演算子の条件は捨てる）。
pub fn clean_rules(rules: &[ColorRule]) -> Vec<ColorRule> {
    rules
        .iter()
        .map(|rule| ColorRule {
            name: if rule.name.is_empty() { "ルール".into() } else { rule.name.clone() },
            color: rule.color.clone(),
            conditions: rule.conditions.iter().filter(|c| operator_label(&c.op).is_some()).cloned().collect(),
            enabled: rule.enabled,
            match_any: rule.match_any,
        })
        .collect()
}

/// 試験パターンの設定。おかしな値は標準の値にする（列名とシート名は空白も含めてそのまま）。
/// 特殊な列は、列名が空・同じ列名の 2 つ目を捨て、値が空・同じ値の 2 つ目・色がおかしいものを捨てる。
pub fn clean_pattern_settings(raw: &PatternSettings) -> PatternSettings {
    let default = PatternSettings::default();
    let cell = |text: &str, fallback: &str| {
        let cell = py_strip(text).to_uppercase();
        if !cell.is_empty() && check_cell(&cell).is_none() {
            cell
        } else {
            fallback.to_owned()
        }
    };
    let color = py_strip(&raw.color);
    let mut special: Vec<SpecialColumn> = Vec::new();
    for entry in &raw.special {
        if py_strip(&entry.column).is_empty() || special.iter().any(|s| s.column == entry.column) {
            continue;
        }
        let mut seen = std::collections::HashSet::new();
        let mut colors = Vec::new();
        for (value, color) in &entry.colors {
            let color = py_strip(color);
            let key = value_key_text(value);
            if key.is_empty() || !is_color(color) || !seen.insert(key) {
                continue;
            }
            colors.push((value.clone(), color.to_lowercase()));
        }
        special.push(SpecialColumn { column: entry.column.clone(), colors });
    }
    PatternSettings {
        sheet: raw.sheet.clone(),
        time_cell: cell(&raw.time_cell, &default.time_cell),
        column_cell: cell(&raw.column_cell, &default.column_cell),
        time_column: raw.time_column.clone(),
        color: if is_color(color) { color.to_lowercase() } else { DEFAULT_PATTERN_COLOR.into() },
        special,
    }
}

fn pattern_from_toml(raw: Option<&TomlTable>) -> PatternSettings {
    let empty = TomlTable::new();
    let raw = raw.unwrap_or(&empty);
    let special = tables(raw.get("special"))
        .into_iter()
        .map(|entry| SpecialColumn {
            column: text(entry, "column"),
            colors: match entry.get("colors") {
                Some(Toml::Table(colors)) => {
                    colors.iter().map(|(value, color)| (value.clone(), color.as_str().unwrap_or("").to_owned())).collect()
                }
                _ => vec![],
            },
        })
        .collect();
    clean_pattern_settings(&PatternSettings {
        sheet: text(raw, "sheet"),
        time_cell: text(raw, "time_cell"),
        column_cell: text(raw, "column_cell"),
        time_column: text(raw, "time_column"),
        color: text(raw, "color"),
        special,
    })
}

fn font_size_of(size: i64) -> Option<u32> {
    u32::try_from(size).ok().filter(|s| (MIN_FONT_SIZE..=MAX_FONT_SIZE).contains(s))
}

fn clean_file_pattern(pattern: &str) -> String {
    let pattern = py_strip(pattern);
    if check_file_pattern(pattern).is_none() { pattern.to_owned() } else { DEFAULT_FILE_PATTERN.into() }
}

/// TOML を読んだ表から値を作る。形の違う値や知らない項目は無視して標準の値にする。
pub fn values_from_toml(data: &TomlTable) -> SettingsValues {
    let empty = TomlTable::new();
    let section = |key: &str| sub_table(data, key).unwrap_or(&empty);
    let mut values = SettingsValues::default();

    let display = section("display");
    values.font_size = int(display, "font_size").and_then(font_size_of);
    values.combine_files = display.get("combine_files").and_then(Toml::as_bool) == Some(true);
    values.theme = text_of(display.get("theme")).and_then(Theme::from_key).unwrap_or_default();

    let files = section("files");
    values.file_pattern = clean_file_pattern(text_of(files.get("file_pattern")).unwrap_or(DEFAULT_FILE_PATTERN));

    values.priority = names(section("priority").get("columns"));
    values.column_sets = sets_from_toml(data.get("column_sets"));
    let exclude = section("exclude");
    values.active_exclude_set = text(exclude, "active");
    values.exclude_sets = sets_from_toml(exclude.get("sets"));
    values.color_rules = rules_from_toml(data.get("color_rules"));

    let aux = section("aux");
    let file_name = py_strip(&text(aux, "file_name")).to_owned();
    values.aux = AuxSettings {
        file_name: if check_aux_file_name(&file_name).is_some() { String::new() } else { file_name },
        main_key: text(aux, "main_key"),
        aux_key: text(aux, "aux_key"),
        header_prefix: text(aux, "header_prefix"),
        row_prefix: text_of(aux.get("row_prefix")).unwrap_or(DEFAULT_ROW_PREFIX).to_owned(),
        hidden_columns: names(aux.get("hidden_columns")),
    };

    values.pattern = pattern_from_toml(sub_table(data, "test_pattern"));

    let source = section("c_source");
    values.c_source_file = text(source, "file");
    let name_or = |key: &str, default: &str| {
        let value = py_strip(&text(source, key)).to_owned();
        if value.is_empty() { default.to_owned() } else { value }
    };
    let field = |key: &str, default: usize| int(source, key).and_then(|n| usize::try_from(n).ok()).filter(|&n| n > 0).unwrap_or(default);
    values.c_source_spec = CSourceSpec {
        struct_type: name_or("struct_type", DEFAULT_STRUCT_TYPE),
        array_name: name_or("array_name", DEFAULT_ARRAY_NAME),
        column_field: field("column_field", DEFAULT_COLUMN_FIELD),
        japanese_field: field("japanese_field", DEFAULT_JAPANESE_FIELD),
    };

    let window = section("window");
    let (width, height) = (int(window, "width").unwrap_or(0), int(window, "height").unwrap_or(0));
    if width > 0 && height > 0 {
        values.window = Some(WindowGeometry {
            x: int(window, "x").unwrap_or(0),
            y: int(window, "y").unwrap_or(0),
            width,
            height,
            maximized: window.get("maximized").and_then(Toml::as_bool) == Some(true),
        });
    }

    let state = section("state");
    values.last_folder = text(state, "last_folder");
    values.sets_file_folder = text(state, "sets_file_folder");
    values
}

/// TOML の文字を読む。先頭の BOM は飛ばす。読めなければ理由。
pub fn parse_toml(data: &[u8]) -> Result<TomlTable, String> {
    let data = data.strip_prefix(b"\xef\xbb\xbf").unwrap_or(data);
    let text = std::str::from_utf8(data).map_err(|e| format!("UTF-8 として読めません: {e}"))?;
    text.parse::<TomlTable>().map_err(|e| toml_error_text(text, &e))
}

/// TOML の読み込みエラーを 1 行の文にする（Python 版の tomllib と同じく、何行目・何文字目か）。
fn toml_error_text(text: &str, error: &toml::de::Error) -> String {
    let message = error.message().trim_end().replace('\n', " ");
    let Some(span) = error.span() else {
        return message;
    };
    let before = &text[..span.start.min(text.len())];
    let line = before.matches('\n').count() + 1;
    let column = before.rsplit('\n').next().map_or(0, |s| s.chars().count()) + 1;
    format!("{message} (at line {line}, column {column})")
}

// ---- 書き出し ----

/// TOML の文字列。JSON の書き方と同じだが、DEL は TOML ではそのまま書けないので逃がす。
pub fn toml_string(text: &str) -> String {
    serde_json::to_string(text).expect("文字列は JSON にできる").replace('\u{7f}', "\\u007f")
}

/// 文字列の配列。長いときは 1 行に 1 つずつ書く。
pub fn toml_names<S: AsRef<str>>(names: &[S]) -> String {
    let items: Vec<String> = names.iter().map(|n| toml_string(n.as_ref())).collect();
    let one_line = format!("[{}]", items.join(", "));
    if one_line.chars().count() <= 80 {
        return one_line;
    }
    let mut out = String::from("[\n");
    for item in items {
        out += &format!("    {item},\n");
    }
    out + "]"
}

const FILE_COMMENT: &[&str] = &[
    "CSV ビュアー（csv_viewer）の設定ファイル（TOML 形式）。",
    "# で始まる行は説明で、アプリは読みません。アプリは設定を変えるたびにこのファイルを書き直し、",
    "説明は付け直します（自分で書いたコメントや並べ替えは残りません）。",
    "アプリを開いたまま書き換えたときは、「設定」→「設定ファイルを読み直す」で読み込めます。",
    "このファイルを消すと、すべての設定が初期状態に戻ります。",
];

struct Writer {
    lines: Vec<String>,
}

impl Writer {
    fn comments<S: AsRef<str>>(&mut self, lines: &[S]) {
        self.lines.extend(lines.iter().map(|l| format!("# {}", l.as_ref())));
    }

    fn section<S: AsRef<str>>(&mut self, name: &str, comment: &[S]) {
        self.lines.push(String::new());
        self.comments(comment);
        self.lines.push(format!("[{name}]"));
    }

    fn item<S: AsRef<str>>(&mut self, key: &str, value: impl AsRef<str>, comment: &[S]) {
        self.comments(comment);
        self.lines.push(format!("{key} = {}", value.as_ref()));
    }

    fn line(&mut self, line: impl Into<String>) {
        self.lines.push(line.into());
    }
}

const NONE: &[&str] = &[];

fn bool_text(value: bool) -> &'static str {
    if value { "true" } else { "false" }
}

/// 値を、説明のコメント付きの TOML にする。標準の値の項目もすべて書く。
pub fn values_to_toml(values: &SettingsValues) -> String {
    let mut w = Writer { lines: vec![] };
    let mut head: Vec<String> = FILE_COMMENT.iter().map(|s| s.to_string()).collect();
    head.push(format!("列の日本語名は隣の {NAMES_FILE_NAME}（1 列目が列名、2 列目が日本語名）にあります。"));
    w.comments(&head);

    w.section("display", &["表示"]);
    w.item(
        "font_size",
        values.font_size.unwrap_or(0).to_string(),
        &[format!("表の文字サイズ（pt、{MIN_FONT_SIZE}〜{MAX_FONT_SIZE}）。0 なら Windows の標準のサイズ。")],
    );
    w.item(
        "theme",
        toml_string(values.theme.key()),
        &["画面の明るさ。auto（Windows の設定に合わせる）、light（明るい）、dark（暗い）。", "「表示」→「テーマ」でも変えられる。"],
    );
    w.item(
        "combine_files",
        bool_text(values.combine_files),
        &[
            "「全部つなげて表示」（全ファイルを 1 つの表にする）。true ならフォルダを開いたときにつなげる。",
            "メニューでオン／オフを切り替えるとアプリが書き換える。",
        ],
    );

    w.section("files", &["読み込むファイル"]);
    w.item(
        "file_pattern",
        toml_string(&values.file_pattern),
        &[
            "読み込むファイル名の形。# が番号の部分（例: OC_#.csv、LOG_#.csv、OC_#_result.csv）。".to_owned(),
            format!("大文字小文字は区別しない。標準は {DEFAULT_FILE_PATTERN}。"),
        ],
    );

    w.section("priority", &["優先列（固定列のすぐ右に並べる列）"]);
    w.item("columns", toml_names(&values.priority), &["列名の一覧。列名は完全一致（大文字小文字・前後の空白も区別する）。"]);

    w.line("");
    w.comments(&[
        "列セット（名前を付けた優先列の並び）。1 つごとに [[column_sets]] を書く。",
        "上から 9 個までは Ctrl+1〜Ctrl+9 で切り替える。「列」→「列セットの管理…」でも編集できる。",
        "例:",
        "  [[column_sets]]",
        "  name = \"売上\"",
        "  columns = [\"sales\", \"cost\"]",
    ]);
    for set in &values.column_sets {
        w.line("[[column_sets]]");
        w.item("name", toml_string(&set.name), NONE);
        w.item("columns", toml_names(&set.columns), NONE);
        w.line("");
    }

    w.section(
        "exclude",
        &[
            "変化フィルタ（変化した行だけ・変化したセルを強調）の除外リスト。",
            "除外リストは 1 つごとに [[exclude.sets]] を書く（name と、変化を比べない列名の columns）。",
            "「表示」→「除外リストの編集…」でも編集できる。",
        ],
    );
    w.item(
        "active",
        toml_string(&values.active_exclude_set),
        &["使う除外リストの名前。空欄なら「除外なし」（固定列のほかは全列を比べる）。"],
    );
    for set in &values.exclude_sets {
        w.line("");
        w.line("[[exclude.sets]]");
        w.item("name", toml_string(&set.name), NONE);
        w.item("columns", toml_names(&set.columns), NONE);
    }

    w.line("");
    let mut rule_comment: Vec<String> = vec![
        "行の色のルール。1 つごとに [[color_rules]] を書き、条件は [[color_rules.conditions]] で 1 つずつ書く".into(),
        "（条件がすべて当てはまる行に色をつける。match = \"any\" なら、どれかが当てはまる行）。".into(),
        "「行の色」→「色のルール…」でも編集できる。".into(),
        "test に使えるもの:".into(),
    ];
    rule_comment.extend(OPERATORS.iter().map(|(op, label, _)| format!("  {op}: {label}")));
    rule_comment.push("value2 は between の上の値。".into());
    w.comments(&rule_comment);
    for rule in &values.color_rules {
        w.line("[[color_rules]]");
        w.item("name", toml_string(&rule.name), NONE);
        w.item("color", toml_string(&rule.color), NONE);
        w.item("enabled", bool_text(rule.enabled), NONE);
        if rule.match_any {
            w.item("match", toml_string("any"), NONE);
        }
        for condition in &rule.conditions {
            w.line("  [[color_rules.conditions]]");
            w.line(format!("  column = {}", toml_string(&condition.column)));
            w.line(format!("  test = {}", toml_string(&condition.op)));
            w.line(format!("  value = {}", toml_string(&condition.value)));
            if !condition.value2.is_empty() {
                w.line(format!("  value2 = {}", toml_string(&condition.value2)));
            }
        }
        w.line("");
    }

    let aux = &values.aux;
    w.section("aux", &["補助 CSV の差し込み（「設定」→「設定…」→「補助 CSV」でも変えられる）"]);
    w.item(
        "file_name",
        toml_string(&aux.file_name),
        &[
            "差し込む補助 CSV のファイル名（開いたフォルダの直下から読む）。空欄なら差し込みを使わない。",
            "# を入れると（例: event_#.csv）、当てはまるファイルを番号の順につなげて 1 つの補助 CSV にする。",
        ],
    );
    w.item(
        "main_key",
        toml_string(&aux.main_key),
        &[
            "メインの CSV のキー列の列名。空欄なら aux_key と同じ名前の列（なければ 1 列目）。",
            "列名は完全一致（大文字小文字・前後の空白も区別する）。",
        ],
    );
    w.item(
        "aux_key",
        toml_string(&aux.aux_key),
        &[
            "補助 CSV のキー列の列名。空欄なら main_key と同じ名前の列（なければ 1 列目）。",
            "メインと名前が違ってもよい（例: main_key = \"date\"、aux_key = \" date\"）。",
        ],
    );
    w.item("header_prefix", toml_string(&aux.header_prefix), &["補助の列の見出しの頭に付ける文字。空欄なら列名そのまま。"]);
    w.item("row_prefix", toml_string(&aux.row_prefix), &[format!("補助の行の行番号の頭に付ける文字。標準は {DEFAULT_ROW_PREFIX}")]);
    w.item("hidden_columns", toml_names(&aux.hidden_columns), &["表示しない補助の列の列名の一覧。"]);

    let pattern = &values.pattern;
    w.section("test_pattern", &["試験パターン（xlsm）の取り込み（「設定」→「設定…」→「試験パターン」でも変えられる）"]);
    w.item("sheet", toml_string(&pattern.sheet), &["読むシートの名前。空欄ならいちばん左のシート。"]);
    w.item("time_cell", toml_string(&pattern.time_cell), &["時刻の先頭のセル。ここから下へ、最初の空欄の手前まで読む。"]);
    w.item("column_cell", toml_string(&pattern.column_cell), &["列名の先頭のセル。ここから右へ、最初の空欄の手前まで読む。"]);
    w.item(
        "time_column",
        toml_string(&pattern.time_column),
        &[
            "メインの CSV の時刻の列名。空欄なら補助 CSV のキー列と同じ列。",
            "時・分・秒だけで比べる（日付は無視し、秒より細かいところは切り捨てる）。",
        ],
    );
    w.item(
        "color",
        toml_string(&pattern.color),
        &["試験パターンの時刻の行を塗る標準の色（#rrggbb）。特殊な列に値がないか、一覧にない値の時刻に使う。"],
    );
    w.comments(&[
        "特殊な列（優先列に入れず、値ごとに時刻の行の色を変える）。1 列ごとに [[test_pattern.special]] を書く。",
        "上ほど優先（同じ時刻に複数の特殊な列の値があれば、一覧にある値を持つ上の列の色）。",
        "値は前後の空白を無視して比べ、数値なら 1 と 1.0 は同じ。例:",
        "  [[test_pattern.special]]",
        "  column = \"mode\"",
        "  colors = { \"ON\" = \"#ffb3b3\", \"OFF\" = \"#d9d9d9\" }",
    ]);
    for special in &pattern.special {
        w.line("[[test_pattern.special]]");
        w.item("column", toml_string(&special.column), NONE);
        let pairs: Vec<String> =
            special.colors.iter().map(|(value, color)| format!("{} = {}", toml_string(value), toml_string(color))).collect();
        w.item("colors", if pairs.is_empty() { "{}".to_owned() } else { format!("{{ {} }}", pairs.join(", ")) }, NONE);
        w.line("");
    }

    let spec = &values.c_source_spec;
    w.section("c_source", &["列の日本語名を取り出す C のソース（「設定」→「設定…」→「日本語名」でも変えられる）"]);
    w.item("file", toml_string(&values.c_source_file), &["C のソースファイルの場所。"]);
    w.item(
        "struct_type",
        toml_string(&spec.struct_type),
        &[format!("「型名 配列名[] = {{ ... }};」の型名の部分。標準は {DEFAULT_STRUCT_TYPE}")],
    );
    w.item("array_name", toml_string(&spec.array_name), &[format!("配列の名前。標準は {DEFAULT_ARRAY_NAME}")]);
    w.item(
        "column_field",
        spec.column_field.to_string(),
        &[format!("配列の各要素 {{ ... }} の何番目（1 始まり）に CSV の列名が入っているか。標準は {DEFAULT_COLUMN_FIELD}")],
    );
    w.item(
        "japanese_field",
        spec.japanese_field.to_string(),
        &[format!("配列の各要素 {{ ... }} の何番目（1 始まり）に日本語名が入っているか。標準は {DEFAULT_JAPANESE_FIELD}")],
    );

    let window = values.window;
    w.section("window", &["ウィンドウの位置と大きさ（終了時にアプリが書く。width か height が 0 なら初期の大きさ）"]);
    w.item("x", window.map_or(0, |g| g.x).to_string(), NONE);
    w.item("y", window.map_or(0, |g| g.y).to_string(), NONE);
    w.item("width", window.map_or(0, |g| g.width).to_string(), NONE);
    w.item("height", window.map_or(0, |g| g.height).to_string(), NONE);
    w.item("maximized", bool_text(window.is_some_and(|g| g.maximized)), NONE);

    w.section("state", &["アプリが覚えておくだけの値"]);
    w.item(
        "last_folder",
        toml_string(&values.last_folder),
        &["前回開いたフォルダ（「フォルダを開く…」の最初の場所に使うだけ。自動では読まない）。"],
    );
    w.item(
        "sets_file_folder",
        toml_string(&values.sets_file_folder),
        &["列セットや日本語名をインポート／エクスポートしたときのフォルダ。"],
    );
    w.lines.join("\n").replace("\n\n\n", "\n\n") + "\n"
}

// ---- ファイル ----

/// path を path+suffix に名前を変えて残す（同じ名前があれば上書き）。
fn rename_aside(path: &Path, suffix: &str) -> std::io::Result<PathBuf> {
    let mut name = path.file_name().unwrap_or_default().to_os_string();
    name.push(suffix);
    let target = path.with_file_name(name);
    std::fs::rename(path, &target)?;
    Ok(target)
}

fn file_name(path: &Path) -> String {
    path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

type Callback<T> = Option<Box<dyn FnMut() -> T + Send>>;

/// 設定の値を持ち、変えるたびに TOML ファイルに書く。
///
/// on_conflict: 書く前にファイルが外で変わっていたら呼ぶ。true を返せば読み直す（アプリの変更は捨てる）、
///              false なら上書きする。None なら上書きする。
/// on_reloaded: on_conflict で読み直したあとに呼ぶ（画面に反映するため）。
/// on_error: 書けなかったときに理由を渡して呼ぶ。
pub struct AppSettings {
    pub path: PathBuf,
    pub names_path: PathBuf,
    /// 読み込みで困ったこと（起動時に知らせる）。なければ空
    pub problem: String,
    pub on_conflict: Callback<bool>,
    pub on_reloaded: Callback<()>,
    pub on_error: Option<Box<dyn FnMut(String) + Send>>,
    values: SettingsValues,
    names: Vec<Entry>,
    /// 最後に読んだか書いたファイルの中身
    written: Option<Vec<u8>>,
}

impl AppSettings {
    pub fn new(path: impl Into<PathBuf>) -> Self {
        let path = path.into();
        let names_path = path.with_file_name(NAMES_FILE_NAME);
        let mut settings = Self {
            path,
            names_path,
            problem: String::new(),
            on_conflict: None,
            on_reloaded: None,
            on_error: None,
            values: SettingsValues::default(),
            names: vec![],
            written: None,
        };
        settings.load();
        settings
    }

    /// exe の隣（書けなければ %APPDATA%）の設定ファイル。
    pub fn open_default() -> Self {
        Self::new(default_settings_path())
    }

    fn load(&mut self) {
        self.problem.clear();
        self.values = SettingsValues::default();
        self.names = self.load_names();
        if !self.path.exists() {
            self.write(); // 項目がすべて分かるよう、標準の値で作っておく
            return;
        }
        match std::fs::read(&self.path).map_err(|e| e.to_string()).and_then(|data| parse_toml(&data).map(|t| (data, t))) {
            Ok((data, table)) => {
                self.values = values_from_toml(&table);
                self.written = Some(data);
            }
            Err(error) => self.set_aside_broken(&error),
        }
    }

    fn load_names(&mut self) -> Vec<Entry> {
        if !self.names_path.exists() {
            return vec![];
        }
        load_names_csv(&self.names_path).unwrap_or_else(|error| {
            self.problem = format!("日本語名のファイル {} を読めませんでした: {error}", file_name(&self.names_path));
            vec![]
        })
    }

    fn set_aside_broken(&mut self, error: &str) {
        let kept = match rename_aside(&self.path, ".broken") {
            Ok(broken) => format!("{} に名前を変えて残し、", file_name(&broken)),
            Err(_) => String::new(),
        };
        self.problem =
            format!("設定ファイル {} を読めませんでした（{error}）。{kept}標準の設定で始めました。", file_name(&self.path));
        self.values = SettingsValues::default();
        self.written = None;
        self.write();
    }

    /// ファイルから読み直す（手で直した内容を使う）。
    pub fn reload(&mut self) {
        self.written = None;
        self.load();
    }

    fn write(&mut self) {
        let data = values_to_toml(&self.values).into_bytes();
        match std::fs::write(&self.path, &data) {
            Ok(()) => self.written = Some(data),
            Err(error) => {
                if let Some(on_error) = self.on_error.as_mut() {
                    on_error(format!("設定ファイルを保存できませんでした: {error}"));
                }
            }
        }
    }

    fn changed_outside(&self) -> bool {
        let Some(written) = &self.written else { return false };
        std::fs::read(&self.path).is_ok_and(|now| &now != written)
    }

    /// 今の値をファイルに書く。外で変わっていたら聞く（読み直すなら書かない）。
    pub fn save(&mut self) {
        if self.changed_outside() && self.on_conflict.as_mut().is_some_and(|ask| ask()) {
            self.reload();
            if let Some(on_reloaded) = self.on_reloaded.as_mut() {
                on_reloaded();
            }
            return;
        }
        self.write();
    }

    /// 値を変える。同じ値なら何もしない。
    pub fn update(&mut self, change: impl FnOnce(&mut SettingsValues)) {
        let mut values = self.values.clone();
        change(&mut values);
        if values != self.values {
            self.values = values;
            self.save();
        }
    }

    pub fn values(&self) -> &SettingsValues {
        &self.values
    }

    pub fn set_last_folder(&mut self, value: &str) {
        self.update(|v| v.last_folder = value.into());
    }

    pub fn set_sets_file_folder(&mut self, value: &str) {
        self.update(|v| v.sets_file_folder = value.into());
    }

    pub fn set_combine_files(&mut self, value: bool) {
        self.update(|v| v.combine_files = value);
    }

    pub fn set_theme(&mut self, value: Theme) {
        self.update(|v| v.theme = value);
    }

    /// 範囲の外なら「決めていない」（OS の標準）にする。
    pub fn set_font_size(&mut self, value: i64) {
        self.update(|v| v.font_size = font_size_of(value));
    }

    pub fn set_priority(&mut self, names: &[String]) {
        self.update(|v| v.priority = names.to_vec());
    }

    /// おかしな形なら標準の形にする。
    pub fn set_file_pattern(&mut self, value: &str) {
        self.update(|v| v.file_pattern = clean_file_pattern(value));
    }

    pub fn set_pattern_settings(&mut self, value: &PatternSettings) {
        self.update(|v| v.pattern = clean_pattern_settings(value));
    }

    /// キー列の列名は空白も含めてそのまま（列名は完全一致で探す）。ファイル名だけ前後の空白を取る。
    pub fn set_aux_settings(&mut self, value: &AuxSettings) {
        let mut value = value.clone();
        value.file_name = py_strip(&value.file_name).to_owned();
        self.update(|v| v.aux = value);
    }

    pub fn set_color_rules(&mut self, rules: &[ColorRule]) {
        self.update(|v| v.color_rules = clean_rules(rules));
    }

    pub fn set_column_sets(&mut self, sets: &[ColumnSet]) {
        self.update(|v| v.column_sets = sets.to_vec());
    }

    pub fn set_exclude_sets(&mut self, sets: &[ColumnSet]) {
        self.update(|v| v.exclude_sets = sets.to_vec());
    }

    pub fn set_active_exclude_set(&mut self, name: &str) {
        self.update(|v| v.active_exclude_set = name.into());
    }

    pub fn set_c_source_spec(&mut self, spec: &CSourceSpec) {
        self.update(|v| v.c_source_spec = spec.clone());
    }

    pub fn set_c_source_file(&mut self, value: &str) {
        self.update(|v| v.c_source_file = value.into());
    }

    pub fn set_window(&mut self, value: Option<WindowGeometry>) {
        self.update(|v| v.window = value);
    }

    pub fn column_names(&self) -> &[Entry] {
        &self.names
    }

    pub fn set_column_names(&mut self, entries: Vec<Entry>) {
        if entries == self.names {
            return;
        }
        self.names = entries;
        if let Err(error) = save_names_csv(&self.names_path, &self.names) {
            if let Some(on_error) = self.on_error.as_mut() {
                on_error(format!("日本語名のファイルを保存できませんでした: {error}"));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{Arc, Mutex};

    fn strings(items: &[&str]) -> Vec<String> {
        items.iter().map(|s| s.to_string()).collect()
    }

    fn read(path: &Path) -> String {
        std::fs::read_to_string(path).unwrap()
    }

    #[test]
    fn new_file_has_every_item_with_comments() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("csv_viewer.toml");
        AppSettings::new(&path);
        let text = read(&path);
        let data: TomlTable = text.parse().unwrap();
        let mut keys: Vec<&str> = data.keys().map(String::as_str).collect();
        keys.sort();
        assert_eq!(keys, ["aux", "c_source", "display", "exclude", "files", "priority", "state", "test_pattern", "window"]);
        assert_eq!(data["c_source"]["struct_type"].as_str(), Some("ValueInfo"));
        assert_eq!(data["c_source"]["column_field"].as_integer(), Some(8));
        assert_eq!(data["files"]["file_pattern"].as_str(), Some("OC_#.csv"));
        assert_eq!(data["display"]["theme"].as_str(), Some("auto"));
        assert!(text.contains("# 表の文字サイズ") && text.contains("  between: "));
        assert!(!text.contains("cache_limit_mb"));
    }

    #[test]
    fn values_round_trip_through_toml_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("csv_viewer.toml");
        let mut s = AppSettings::new(&path);
        s.set_last_folder(r"C:\データ\フォルダ");
        s.set_priority(&strings(&["金額", " 引用\"符"]));
        s.set_column_sets(&[ColumnSet::new("請求", &["金額", "請求日"]), ColumnSet::new("空", &[])]);
        s.set_exclude_sets(&[ColumnSet::new("毎回", &["tick"])]);
        s.set_active_exclude_set("毎回");
        let rules = vec![
            ColorRule {
                name: "警報".into(),
                color: "#ffcc00".into(),
                conditions: vec![Condition::new("mode", "equals", "ALARM", ""), Condition::new("v", "between", "1", "5")],
                enabled: true,
                match_any: false,
            },
            ColorRule {
                name: "どれか".into(),
                color: "#00ccff".into(),
                conditions: vec![Condition::new("mode", "equals", "A", ""), Condition::new("mode", "equals", "B", "")],
                enabled: true,
                match_any: true,
            },
        ];
        s.set_color_rules(&rules);
        let aux = AuxSettings {
            file_name: "ev_#.csv".into(),
            main_key: "date".into(),
            aux_key: " date".into(),
            header_prefix: "[補] ".into(),
            row_prefix: "E".into(),
            hidden_columns: strings(&["level"]),
        };
        s.set_aux_settings(&aux);
        let spec = CSourceSpec { struct_type: "Other".into(), array_name: "Table".into(), column_field: 2, japanese_field: 3 };
        s.set_c_source_spec(&spec);
        s.set_c_source_file("C:/src/a.c");
        s.set_font_size(12);
        s.set_theme(Theme::Dark);
        s.set_file_pattern("LOG_#.csv");
        let window = WindowGeometry { x: -8, y: 20, width: 900, height: 700, maximized: true };
        s.set_window(Some(window));

        let again = AppSettings::new(&path);
        let v = again.values();
        assert_eq!(v.last_folder, r"C:\データ\フォルダ");
        assert_eq!(v.priority, ["金額", " 引用\"符"]);
        assert_eq!(v.column_sets, [ColumnSet::new("請求", &["金額", "請求日"]), ColumnSet::new("空", &[])]);
        assert_eq!(v.exclude_sets, [ColumnSet::new("毎回", &["tick"])]);
        assert_eq!(v.active_exclude_set, "毎回");
        assert_eq!(v.color_rules, rules);
        assert_eq!(v.aux, aux);
        assert_eq!(v.c_source_spec, spec);
        assert_eq!(v.c_source_file, "C:/src/a.c");
        assert_eq!((v.font_size, v.theme, v.file_pattern.as_str()), (Some(12), Theme::Dark, "LOG_#.csv"));
        assert_eq!(v.window, Some(window));
        assert_eq!(v, s.values());

        let text = read(&path);
        assert!(text.contains("[[column_sets]]") && text.contains("[[exclude.sets]]"));
        assert!(text.contains("[[color_rules.conditions]]") && text.contains("test = \"between\""));
    }

    #[test]
    fn hand_edited_file_is_read() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("csv_viewer.toml");
        std::fs::write(
            &path,
            "\u{feff}
[display]
font_size = 14
theme = \"purple\"
[files]
cache_limit_mb = 3000
[priority]
columns = [\"a\", \"b\", 3]
[[column_sets]]
name = \"セット\"
columns = [\"x\", 5]
[[column_sets]]
name = \" \"
[[color_rules]]
name = \"r\"
color = \"#ff0000\"
enabled = 0
  [[color_rules.conditions]]
  column = \"mode\"
  test = \"equals\"
  value = \"ON\"
  [[color_rules.conditions]]
  column = \"v\"
  op = \"gt\"
  value = 1.5
  [[color_rules.conditions]]
  column = \"v\"
  test = \"bad\"
[[color_rules]]
[c_source]
column_field = \"abc\"
",
        )
        .unwrap();
        let s = AppSettings::new(&path);
        let v = s.values();
        assert_eq!((v.font_size, v.theme), (Some(14), Theme::Auto));
        assert_eq!(v.priority, ["a", "b"]);
        assert_eq!(v.column_sets, [ColumnSet::new("セット", &["x", "5"])]);
        assert_eq!(
            v.color_rules,
            [
                ColorRule {
                    name: "r".into(),
                    color: "#ff0000".into(),
                    conditions: vec![Condition::new("mode", "equals", "ON", ""), Condition::new("v", "gt", "1.5", "")],
                    enabled: false,
                    match_any: false,
                },
                ColorRule { name: "ルール".into(), color: DEFAULT_RULE_COLOR.into(), conditions: vec![], enabled: true, match_any: false },
            ]
        );
        assert_eq!(v.c_source_spec.column_field, 8); // 数でなければ標準の値
        assert!(s.problem.is_empty());
    }

    #[test]
    fn pattern_settings_are_cleaned() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("s.toml");
        let mut s = AppSettings::new(&path);
        let given = PatternSettings {
            sheet: " シート ".into(),
            time_cell: "c5".into(),
            column_cell: "E2".into(),
            time_column: " time".into(),
            color: "#ABCDEF".into(),
            special: vec![],
        };
        s.set_pattern_settings(&given);
        let expected = PatternSettings { time_cell: "C5".into(), color: "#abcdef".into(), ..given };
        assert_eq!(AppSettings::new(&path).values().pattern, expected);
        std::fs::write(&path, "[test_pattern]\ntime_cell = \"12B\"\ncolor = \"red\"\n").unwrap();
        assert_eq!(AppSettings::new(&path).values().pattern, PatternSettings::default());

        let special = vec![
            SpecialColumn { column: "mode".into(), colors: vec![("ON".into(), "#ff0000".into()), ("OFF".into(), "#888888".into())] },
            SpecialColumn { column: "judge".into(), colors: vec![("NG".into(), "#0000ff".into()), ("1".into(), "#00ff00".into())] },
        ];
        s.set_pattern_settings(&PatternSettings { special: special.clone(), ..Default::default() });
        assert_eq!(AppSettings::new(&path).values().pattern.special, special);
        assert!(read(&path).contains("[[test_pattern.special]]"));
        std::fs::write(
            &path,
            "[[test_pattern.special]]\ncolumn = \"mode\"\ncolors = { \"ON\" = \"#FF0000\", \"on \" = \"#00ff00\", \"1\" = \"bad\", \"1.0\" = \"#111111\" }\n\
             [[test_pattern.special]]\ncolumn = \"\"\n",
        )
        .unwrap();
        assert_eq!(
            AppSettings::new(&path).values().pattern.special,
            [SpecialColumn {
                column: "mode".into(),
                colors: vec![
                    ("ON".into(), "#ff0000".into()),
                    ("on ".into(), "#00ff00".into()),
                    ("1.0".into(), "#111111".into())
                ]
            }]
        );
    }

    #[test]
    fn column_names_are_kept_in_separate_csv() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("csv_viewer.toml");
        let mut s = AppSettings::new(&path);
        let entries = vec![("price".to_string(), "価格".to_string()), ("a,b".to_string(), "引用符\"".to_string())];
        s.set_column_names(entries.clone());
        let names_file = dir.path().join("csv_viewer_names.csv");
        assert!(std::fs::read(&names_file).unwrap().starts_with(b"\xef\xbb\xbf"));
        assert!(!read(&path).contains("price"));
        assert_eq!(AppSettings::new(&path).column_names(), entries);
    }

    #[test]
    fn broken_file_is_set_aside() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("csv_viewer.toml");
        std::fs::write(&path, "[display]\nfont_size = = 3\n").unwrap();
        let s = AppSettings::new(&path);
        assert!(s.problem.contains("読めませんでした") && s.problem.contains("line 2"), "{}", s.problem);
        assert!(read(&dir.path().join("csv_viewer.toml.broken")).starts_with("[display]"));
        assert_eq!(s.values().font_size, None);
        assert!(read(&path).parse::<TomlTable>().is_ok()); // 標準の設定で作り直す
    }

    #[test]
    fn outside_change_asks_before_writing() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("csv_viewer.toml");
        let mut s = AppSettings::new(&path);
        s.set_font_size(10);
        std::fs::write(&path, read(&path).replace("font_size = 10", "font_size = 20")).unwrap();

        let asked = Arc::new(Mutex::new(0));
        let reloaded = Arc::new(Mutex::new(0));
        let (a, r) = (asked.clone(), reloaded.clone());
        s.on_conflict = Some(Box::new(move || {
            *a.lock().unwrap() += 1;
            true // 読み直す
        }));
        s.on_reloaded = Some(Box::new(move || *r.lock().unwrap() += 1));
        s.set_priority(&strings(&["x"]));
        assert_eq!((*asked.lock().unwrap(), *reloaded.lock().unwrap()), (1, 1));
        assert_eq!(s.values().font_size, Some(20)); // 手で直した内容を使い、アプリの変更は捨てる
        assert!(s.values().priority.is_empty());

        std::fs::write(&path, read(&path).replace("font_size = 20", "font_size = 21")).unwrap();
        s.on_conflict = Some(Box::new(|| false)); // 上書きする
        s.set_priority(&strings(&["y"]));
        let again = AppSettings::new(&path);
        assert_eq!((again.values().priority.clone(), again.values().font_size), (strings(&["y"]), Some(20)));

        let a = asked.clone();
        s.on_conflict = Some(Box::new(move || {
            *a.lock().unwrap() += 1;
            true
        }));
        s.set_priority(&strings(&["z"])); // 外で変わっていなければ聞かない
        assert_eq!(*asked.lock().unwrap(), 1);
    }

    #[test]
    fn long_name_lists_are_one_per_line() {
        assert_eq!(toml_names(&["a", "b"]), "[\"a\", \"b\"]");
        let long: Vec<String> = (0..20).map(|i| format!("column_{i}")).collect();
        assert!(toml_names(&long).starts_with("[\n    \"column_0\",\n"));
        assert_eq!(toml_string("a\u{7f}\"\n"), "\"a\\u007f\\\"\\n\"");
    }
}

#[cfg(test)]
mod toml_error_tests {
    use super::parse_toml;

    #[test]
    fn error_is_one_line_with_position() {
        let error = parse_toml("a = 1\n[display\nx = 2\n".as_bytes()).unwrap_err();
        assert!(!error.contains('\n'), "{error}");
        assert!(error.ends_with("(at line 2, column 9)"), "{error}");
    }

    #[test]
    fn verbatim_prefix_is_removed_from_drive_paths() {
        let strip = |s: &str| super::without_verbatim_prefix(s.into()).to_string_lossy().into_owned();
        assert_eq!(strip(r"\\?\C:\tools\csv_viewer.exe"), r"C:\tools\csv_viewer.exe");
        assert_eq!(strip(r"\\?\UNC\server\share\a.exe"), r"\\?\UNC\server\share\a.exe");
        assert_eq!(strip(r"C:\tools\a.exe"), r"C:\tools\a.exe");
    }
}
