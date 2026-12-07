// Rust とのやりとり。画面の操作は act で送り、新しい状態の写し（Snapshot）を受け取る。
import { invoke } from "@tauri-apps/api/core";

export type ThemeKey = "auto" | "light" | "dark";

export interface Notice {
  text: string;
  ms: number;
}

export interface Message {
  title: string;
  text: string;
  kind: "info" | "warning" | "error";
}

export interface TabInfo {
  number: string;
  name: string;
  /** タブの表示の状態（スクロール・列幅）を覚えるための鍵 */
  key: string;
}

export interface ColumnInfo {
  name: string;
  japanese: string;
  tooltip: string;
  aux: boolean;
}

export interface TableInfo {
  /** 表が変わったら変わる鍵（「表の場所:中身の版」） */
  key: string;
  rowCount: number;
  columns: ColumnInfo[];
  fixedCount: number;
  hasNames: boolean;
  warnings: string[];
  status: string;
  combined: boolean;
  hasManualColors: boolean;
  filterText: string;
  /** 色の絞り込みの一覧（今の表にある色と行数。色のない行は最後） */
  colors: ColorCount[];
  colorFilterOn: boolean;
}

export interface ColorCount {
  /** 小文字の "#rrggbb"。"" は色のない行 */
  color: string;
  /** 色の付き方（色のルールの名前・手動・試験パターン） */
  label: string;
  count: number;
  checked: boolean;
}

export interface SetItem {
  name: string;
  key: string;
  tip: string;
  checked: boolean;
}

export interface Snapshot {
  title: string;
  /** 「フォルダを開く」で最初に出すフォルダ（なければ空） */
  openStart: string;
  /** 「試験パターン取り込み」で最初に出すフォルダ（なければ空） */
  patternStart: string;
  /** 今の優先列の並び */
  priorityText: string;
  defaultSetName: string;
  folder: string | null;
  fileLabel: string;
  placeholder: string;
  tabs: TabInfo[];
  tabIndex: number;
  showTabs: boolean;
  filterText: string;
  table: TableInfo | null;
  changeFilter: boolean;
  changeHighlight: boolean;
  onlyPriority: boolean;
  onlyPriorityEnabled: boolean;
  auxOn: boolean;
  auxEnabled: boolean;
  auxTip: string;
  combinedOn: boolean;
  combinedEnabled: boolean;
  combining: boolean;
  hasPriority: boolean;
  columnSets: SetItem[];
  /** 列セットの選択（0 は優先列なし、-1 は未保存の並び） */
  setIndex: number;
  excludeSets: SetItem[];
  /** 0 は除外なし */
  excludeIndex: number;
  hasPattern: boolean;
  lastRowColor: string | null;
  notices: Notice[];
  messages: Message[];
}

export interface Startup {
  args: string[];
  theme: ThemeKey;
  fontSize: number | null;
  minFontSize: number;
  maxFontSize: number;
  settingsPath: string;
  snapshot: Snapshot;
}

/** 画面の操作（Rust の commands::Action と同じ形）。 */
export type Action =
  | { kind: "refresh" }
  | { kind: "openPath"; path: string }
  | { kind: "reload" }
  | { kind: "selectTab"; index: number }
  | { kind: "stepTab"; step: number; row: number }
  | { kind: "jumpToNumber"; text: string }
  | { kind: "setFilterText"; text: string }
  | { kind: "setChangeFilter"; on: boolean }
  | { kind: "setChangeHighlight"; on: boolean }
  | { kind: "setActiveExcludeSet"; name: string }
  | { kind: "setPriority"; names: string[] }
  | { kind: "togglePriority"; column: number }
  | { kind: "setOnlyPriority"; on: boolean }
  | { kind: "clearPriority" }
  | { kind: "applyColumnSet"; index: number }
  | { kind: "saveColumnSet"; name: string }
  | { kind: "colorRows"; rows: number[]; color: string | null }
  | { kind: "clearManualColors" }
  | { kind: "setColorFilter"; colors: string[] | null }
  | { kind: "colorFilterFromRows"; rows: number[] }
  | { kind: "setAuxInsert"; on: boolean }
  | { kind: "setCombined"; on: boolean }
  | { kind: "cancelCombine" }
  | { kind: "importTestPattern"; path: string; remember: boolean }
  | { kind: "clearTestPattern" }
  | { kind: "reloadSettingsFile" }
  | { kind: "setColumnSets"; sets: ColumnSet[] }
  | { kind: "setExcludeSets"; sets: ColumnSet[]; active: string }
  | { kind: "setColorRules"; rules: ColorRule[] }
  | { kind: "applySettings"; change: SettingsChange }
  | { kind: "setSetsFileFolder"; folder: string };

export interface ActResult {
  snapshot: Snapshot;
  /** 移る先の表示上の行（つなげた表でファイルを移ったとき） */
  row: number | null;
}

export const act = (action: Action) => invoke<ActResult>("act", { action });

export const log = (text: string) => void invoke("log", { message: text });

/** 試験パターンのファイルの拡張子（Python 版の PATTERN_SUFFIX）。 */
export const PATTERN_SUFFIX = ".xlsm";

// ---- ダイアログ ----

export interface ColumnSet {
  name: string;
  columns: string[];
}

export interface Condition {
  column: string;
  op: string;
  value: string;
  value2: string;
}

export interface ColorRule {
  name: string;
  /** "#rrggbb" */
  color: string;
  conditions: Condition[];
  enabled: boolean;
  /** true なら条件のどれかを満たす行（OR）、false ならすべてを満たす行（AND） */
  match_any: boolean;
}

export interface Operator {
  op: string;
  label: string;
  /** 値の数（0・1・2） */
  values: number;
}

export interface CSourceSpec {
  structType: string;
  arrayName: string;
  columnField: number;
  japaneseField: number;
}

export interface AuxSettings {
  fileName: string;
  mainKey: string;
  auxKey: string;
  headerPrefix: string;
  rowPrefix: string;
  hiddenColumns: string[];
}

export interface SpecialColumn {
  column: string;
  /** [値, 色] の並び */
  colors: [string, string][];
}

export interface PatternSettings {
  sheet: string;
  timeCell: string;
  columnCell: string;
  timeColumn: string;
  color: string;
  special: SpecialColumn[];
}

/** 列名と日本語名。 */
export type Entry = [string, string];

export interface DialogData {
  columns: string[];
  fixedCount: number;
  fileName: string;
  japanese: Record<string, string>;
  hasNames: boolean;
  priority: string[];
  columnSets: ColumnSet[];
  excludeSets: ColumnSet[];
  activeExcludeSet: string;
  colorRules: ColorRule[];
  operators: Operator[];
  setsFileFolder: string;
  lastFolder: string;
  cSourceFile: string;
  cSourceSpec: CSourceSpec;
  names: Entry[];
  filePattern: string;
  aux: AuxSettings;
  pattern: PatternSettings;
  auxColumns: string[] | null;
}

export interface SettingsChange {
  cSourceFile: string;
  cSourceSpec: CSourceSpec;
  names: Entry[];
  filePattern: string;
  aux: AuxSettings;
  pattern: PatternSettings;
}

export interface RateRow {
  index: number;
  name: string;
  rate: number;
}

export interface LoadedNames {
  entries: Entry[];
  added: number;
  changed: number;
  removed: number;
}

export type SetsKind = "column" | "exclude";

export const dialogData = (settings: boolean) => invoke<DialogData>("dialog_data", { settings });
export const changeRates = () => invoke<RateRow[]>("change_rates");
export const importSets = (path: string, kind: SetsKind, existing: ColumnSet[]) =>
  invoke<{ sets: ColumnSet[]; conflicts: string[] }>("import_sets", { path, kind, existing });
export const mergeImportedSets = (existing: ColumnSet[], incoming: ColumnSet[], overwrite: boolean) =>
  invoke<ColumnSet[]>("merge_imported_sets", { existing, incoming, overwrite });
export const exportSets = (path: string, kind: SetsKind, sets: ColumnSet[]) =>
  invoke<void>("export_sets", { path, kind, sets });
export const loadCNames = (path: string, spec: CSourceSpec, old: Entry[]) =>
  invoke<LoadedNames>("load_c_names", { path, spec, old });
export const importNames = (path: string, old: Entry[]) => invoke<LoadedNames>("import_names", { path, old });
export const exportNames = (path: string, entries: Entry[]) => invoke<void>("export_names", { path, entries });
export const checkInput = (kind: "filePattern" | "auxFileName" | "cell", text: string) =>
  invoke<string | null>("check_input", { kind, text });
export const isDir = (path: string) => invoke<boolean>("is_dir", { path });
