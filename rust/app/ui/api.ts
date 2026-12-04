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
  | { kind: "setAuxInsert"; on: boolean }
  | { kind: "setCombined"; on: boolean }
  | { kind: "cancelCombine" }
  | { kind: "importTestPattern"; path: string; remember: boolean }
  | { kind: "clearTestPattern" }
  | { kind: "reloadSettingsFile" };

export interface ActResult {
  snapshot: Snapshot;
  /** 移る先の表示上の行（つなげた表でファイルを移ったとき） */
  row: number | null;
}

export const act = (action: Action) => invoke<ActResult>("act", { action });

export const log = (text: string) => void invoke("log", { message: text });

/** 試験パターンのファイルの拡張子（Python 版の PATTERN_SUFFIX）。 */
export const PATTERN_SUFFIX = ".xlsm";
