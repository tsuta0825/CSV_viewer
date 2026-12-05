// CSV ビューア（Rust 版）の画面。状態は Rust の Session が持ち、画面は Snapshot を写して出す。
import {
  CompactSelection,
  DataEditor,
  type DataEditorRef,
  type DrawCellCallback,
  type DrawHeaderCallback,
  type GridCell,
  GridCellKind,
  type GridColumn,
  type GridMouseEventArgs,
  type GridSelection,
  type Item,
  type Rectangle,
  type Theme,
} from "@glideapps/glide-data-grid";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { ask, message, open } from "@tauri-apps/plugin-dialog";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  type Action,
  act,
  type ActResult,
  changeRates,
  dialogData,
  type DialogData,
  log,
  PATTERN_SUFFIX,
  type RateRow,
  type Snapshot,
  type Startup,
  type ThemeKey,
} from "./api";
import { runBench } from "./bench";
import { runOps } from "./benchOps";
import { ColorDialog, CombineProgress, ShortcutsDialog, TextPrompt } from "./dialogs";
import { ColorRulesDialog, ColumnSetsDialog, ExcludeDialog, PriorityDialog } from "./editors";
import { SettingsDialog } from "./settings";
import { type Command, commandOf, commandOfMenu, menuKeyOf } from "./keys";
import {
  ABSENT_COLORS,
  AUX_ROW_COLORS,
  CHANGED_COLORS,
  clampFontSize,
  DEFAULT_FONT_SIZE,
  DEFAULT_ROW_COLOR,
  estimateWidth,
  FONT_FAMILY,
  fontPx,
  headerHeight,
  needsTooltip,
  rowHeight,
  scaleWidths,
  textColorFor,
} from "./layout";
import { type Tile, TileCache } from "./tiles";
import { TabBar, Toolbar } from "./Toolbar";

/** 表の左端の行番号の欄（表の列は 1 つずれる）。 */
const LABEL = 1;
const FILTER_DELAY_MS = 250;
const TOOLTIP_DELAY_MS = 600;

const emptySelection = (): GridSelection => ({ columns: CompactSelection.empty(), rows: CompactSelection.empty() });

/** 表示の状態（スクロール・列幅）を覚える鍵。全部つなげた表は 1 つ。 */
const viewStateKey = (s: Snapshot | null) =>
  s === null ? "" : s.combinedOn ? "combined" : (s.tabs[s.tabIndex]?.key ?? "");

/** 列幅を覚える鍵（補助の列は同じ名前のメインの列と分ける）。 */
const widthKey = (c: { name: string; aux: boolean }) => (c.aux ? `\u0001${c.name}` : c.name);

// 選択・今のセルの色は Python 版と同じ青系。
function gridTheme(dark: boolean, px: number): Partial<Theme> {
  const base: Partial<Theme> = {
    fontFamily: FONT_FAMILY,
    baseFontStyle: `${px}px`,
    headerFontStyle: `${px}px`,
    markerFontStyle: `${Math.max(9, px - 1)}px`,
    editorFontSize: `${px}px`,
    cellHorizontalPadding: 6,
  };
  if (!dark) {
    return { ...base, accentColor: "#1f63c6", accentLight: "rgba(31, 99, 198, 0.22)" };
  }
  return {
    ...base,
    accentColor: "#2f74e0",
    accentLight: "rgba(64, 140, 255, 0.30)",
    bgCell: "#1f1f1f",
    bgCellMedium: "#262626",
    bgHeader: "#2b2b2b",
    bgHeaderHasFocus: "#3a3a3a",
    bgHeaderHovered: "#353535",
    bgBubble: "#2b2b2b",
    textDark: "#e6e6e6",
    textMedium: "#b0b0b0",
    textLight: "#8a8a8a",
    textHeader: "#e6e6e6",
    textHeaderSelected: "#ffffff",
    borderColor: "rgba(255, 255, 255, 0.14)",
    horizontalBorderColor: "rgba(255, 255, 255, 0.08)",
  };
}

/** Windows の設定が暗いか（テーマが「自動」のときに使う）。 */
function useSystemDark(): boolean {
  const query = useMemo(() => window.matchMedia("(prefers-color-scheme: dark)"), []);
  const [dark, setDark] = useState(query.matches);
  useEffect(() => {
    const listener = () => setDark(query.matches);
    query.addEventListener("change", listener);
    return () => query.removeEventListener("change", listener);
  }, [query]);
  return dark;
}

/** ステータスバー。flash の文はしばらく出してから、いつもの文に戻す（Qt の showMessage と同じ）。 */
function useFlash() {
  const [text, setText] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const flash = useCallback((value: string, ms: number) => {
    window.clearTimeout(timer.current);
    setText(value.replace(/\s*\n\s*/g, " ")); // ステータスバーは 1 行
    timer.current = window.setTimeout(() => setText(null), ms);
  }, []);
  return { text, flash };
}

/** 文字列の幅を測る（列幅を決めるため）。 */
function measurer(px: number): (text: string) => number {
  const context = document.createElement("canvas").getContext("2d")!;
  context.font = `${px}px ${FONT_FAMILY}`;
  return (text) => context.measureText(text).width;
}

/** 選んだ行・列のひと続きの範囲（[始め, 終わりの次]）。 */
function spans(selection: CompactSelection): [number, number][] {
  const result: [number, number][] = [];
  for (const index of selection) {
    const last = result[result.length - 1];
    if (last !== undefined && last[1] === index) last[1] = index + 1;
    else result.push([index, index + 1]);
  }
  return result;
}

/** 選んだ範囲を、表の列（行番号の欄を除く）の [上, 下, 左, 右] の並びにする。 */
function selectedRanges(sel: GridSelection, rowCount: number, columnCount: number): [number, number, number, number][] {
  const ranges: [number, number, number, number][] = [];
  if (sel.rows.length > 0) {
    for (const [start, end] of spans(sel.rows)) ranges.push([start, end - 1, 0, columnCount - 1]);
  } else if (sel.columns.length > 0) {
    for (const [start, end] of spans(sel.columns)) {
      const left = Math.max(start, LABEL) - LABEL;
      if (end - 1 >= LABEL) ranges.push([0, rowCount - 1, left, end - 1 - LABEL]);
    }
  } else if (sel.current !== undefined) {
    for (const r of [sel.current.range, ...sel.current.rangeStack]) {
      const right = r.x + r.width - 1;
      if (right >= LABEL) ranges.push([r.y, r.y + r.height - 1, Math.max(r.x, LABEL) - LABEL, right - LABEL]);
    }
  }
  return ranges;
}

/** 選んだ範囲にかかる行（表示上の行番号）。 */
function selectedRows(sel: GridSelection): number[] {
  const rows = new Set<number>();
  for (const r of sel.rows) rows.add(r);
  if (sel.current !== undefined) {
    for (const r of [sel.current.range, ...sel.current.rangeStack]) {
      for (let y = r.y; y < r.y + r.height; y++) rows.add(y);
    }
  }
  return [...rows].sort((a, b) => a - b);
}

/** 行番号の欄を押したら、その行を丸ごと選ぶ（Ctrl・Shift で複数）。 */
function toRowSelection(sel: GridSelection): GridSelection {
  const current = sel.current;
  if (current === undefined || current.cell[0] !== 0) return sel;
  let rows = CompactSelection.empty();
  for (const r of [current.range, ...current.rangeStack]) rows = rows.add([r.y, r.y + r.height]);
  return { ...emptySelection(), rows };
}

type EditorKind = "columns" | "sets" | "exclude" | "rules" | "settings";
type DialogKind = "saveSet" | "shortcuts" | "color" | EditorKind;

interface Tooltip {
  text: string;
  x: number;
  y: number;
}

export function App() {
  const [startup, setStartup] = useState<Startup | null>(null);
  const [themeKey, setThemeKey] = useState<ThemeKey>("auto");
  const systemDark = useSystemDark();
  const dark = themeKey === "dark" || (themeKey === "auto" && systemDark);
  const [fontSize, setFontSize] = useState(DEFAULT_FONT_SIZE);
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [filterText, setFilterText] = useState("");
  const [widths, setWidths] = useState<number[]>([]);
  const [selection, setSelection] = useState<GridSelection>(emptySelection);
  const [progress, setProgress] = useState({ done: 0, total: 0 });
  const [dialog, setDialog] = useState<DialogKind | null>(null);
  const [colorOpen, setColorOpen] = useState(false);
  /** 編集のダイアログに渡す中身（開くときに Rust から取る） */
  const [dialogInfo, setDialogInfo] = useState<{ data: DialogData; rates: RateRow[] } | null>(null);
  const [locationText, setLocationText] = useState("");
  const [tooltip, setTooltip] = useState<Tooltip | null>(null);
  const flash = useFlash();

  const gridRef = useRef<DataEditorRef>(null);
  const filterRef = useRef<HTMLInputElement>(null);
  const jumpRef = useRef<HTMLInputElement>(null);
  const snapRef = useRef(snap);
  const selectionRef = useRef(selection);
  selectionRef.current = selection;
  const fontSizeRef = useRef(fontSize);
  fontSizeRef.current = fontSize;
  const dialogRef = useRef(dialog);
  dialogRef.current = dialog;
  /** 表ごと（タブ・つなげた表）の列幅（列名 → 幅） */
  const widthStore = useRef(new Map<string, Map<string, number>>());
  /** 表ごとのスクロールの位置（左上に見えているセル） */
  const scrollStore = useRef(new Map<string, { x: number; y: number }>());
  const visible = useRef<Rectangle>({ x: 0, y: 0, width: 0, height: 0 });
  const restoring = useRef(false);
  const filterTimer = useRef<number | undefined>(undefined);
  /** 右クリックしたところ（メニューの項目を選んだときに使う） */
  const context = useRef<{ rows: number[]; cell: [number, number] | null; column: number }>({
    rows: [],
    cell: null,
    column: -1,
  });
  const messages = useRef(Promise.resolve());
  const loadingCells = useRef(0);
  const bench = useRef<{ file: string; started: number; ops: boolean } | null>(null);

  const px = fontPx(fontSize);
  const theme = useMemo(() => gridTheme(dark, px), [dark, px]);
  const table = snap?.table ?? null;
  const stateKey = viewStateKey(snap);

  useEffect(() => {
    document.body.dataset.theme = dark ? "dark" : "light";
  }, [dark]);

  // ---- 状態の写しを受け取る ----

  const applySnapshot = useCallback(
    (next: Snapshot) => {
      const previous = snapRef.current;
      snapRef.current = next;
      setSnap(next);
      if (previous === null || viewStateKey(previous) !== viewStateKey(next)) {
        window.clearTimeout(filterTimer.current);
        filterTimer.current = undefined;
        setFilterText(next.filterText);
      }
      for (const notice of next.notices) flash.flash(notice.text, notice.ms);
      for (const m of next.messages) {
        messages.current = messages.current.then(() => message(m.text, { title: m.title, kind: m.kind }).then(() => {}));
      }
      if (previous?.title !== next.title) void getCurrentWindow().setTitle(next.title);
      if (!next.combining) setProgress({ done: 0, total: 0 });
    },
    [flash.flash],
  );

  /** 今のセルの行を row にして、その行をいちばん上に出す（列は今のまま）。 */
  const goToRow = useCallback((row: number) => {
    const column = Math.max(LABEL, selectionRef.current.current?.cell[0] ?? LABEL);
    const chosen: GridSelection = {
      ...emptySelection(),
      current: { cell: [column, row], range: { x: column, y: row, width: 1, height: 1 }, rangeStack: [] },
    };
    selectionRef.current = chosen;
    setSelection(chosen);
    // 選択を変えると表がその行を見えるところまでスクロールするので、その後でいちばん上に出す
    requestAnimationFrame(() =>
      requestAnimationFrame(() => gridRef.current?.scrollTo(column, row, "vertical", 0, 0, { vAlign: "start" })),
    );
  }, []);

  const send = useCallback(
    async (action: Action): Promise<ActResult | null> => {
      document.body.style.cursor = "wait";
      try {
        const result = await act(action);
        applySnapshot(result.snapshot);
        if (result.row !== null) goToRow(result.row);
        return result;
      } catch (error) {
        flash.flash(`できませんでした: ${String(error)}`, 8000);
        return null;
      } finally {
        document.body.style.cursor = "";
      }
    },
    [applySnapshot, goToRow, flash.flash],
  );

  /** 列名フィルタの入力を待たずに反映する（タブを移る前など）。 */
  const flushFilter = useCallback(async () => {
    if (filterTimer.current === undefined) return;
    window.clearTimeout(filterTimer.current);
    filterTimer.current = undefined;
    await send({ kind: "setFilterText", text: filterRef.current?.value ?? "" });
  }, [send]);

  const run = useCallback(
    async (action: Action) => {
      if (action.kind !== "setFilterText") await flushFilter();
      return send(action);
    },
    [flushFilter, send],
  );

  const onFilterText = useCallback(
    (text: string) => {
      setFilterText(text);
      window.clearTimeout(filterTimer.current);
      filterTimer.current = window.setTimeout(() => {
        filterTimer.current = undefined;
        void send({ kind: "setFilterText", text });
      }, FILTER_DELAY_MS);
    },
    [send],
  );

  // ---- フォルダ・試験パターン ----

  const chooseFolder = useCallback(async () => {
    const start = snapRef.current?.openStart || undefined;
    const folder = await open({ directory: true, title: "フォルダを開く", defaultPath: start });
    if (typeof folder === "string") await run({ kind: "openPath", path: folder });
  }, [run]);

  const choosePattern = useCallback(async () => {
    const start = snapRef.current?.patternStart || undefined;
    const path = await open({
      title: "試験パターン取り込み",
      defaultPath: start,
      filters: [{ name: "試験パターン", extensions: ["xlsm"] }],
    });
    if (typeof path === "string") await run({ kind: "importTestPattern", path, remember: true });
  }, [run]);

  // ---- 文字サイズ ----

  const changeFontSize = useCallback(
    (size: number) => {
      if (startup === null) return;
      const next = clampFontSize(size, startup.minFontSize, startup.maxFontSize);
      const old = fontSizeRef.current;
      if (next === old) return;
      const ratio = fontPx(next) / fontPx(old);
      for (const store of widthStore.current.values()) {
        for (const [name, width] of store) store.set(name, scaleWidths([width], ratio)[0]);
      }
      setWidths((w) => scaleWidths(w, ratio));
      setFontSize(next);
      void invoke("set_font_size", { size: next });
      flash.flash(`文字サイズ: ${next} pt`, 2000);
    },
    [startup, flash.flash],
  );

  // ---- コピー ----

  const copyRanges = useCallback(
    async (ranges: [number, number, number, number][]) => {
      const t = snapRef.current?.table;
      if (!t || ranges.length === 0) return;
      try {
        await invoke("copy_region", { key: t.key, ranges });
      } catch (error) {
        flash.flash(`コピーできませんでした: ${String(error)}`, 5000);
      }
    },
    [flash.flash],
  );

  const copySelection = useCallback(async () => {
    const t = snapRef.current?.table;
    if (!t) return;
    await copyRanges(selectedRanges(selectionRef.current, t.rowCount, t.columns.length));
  }, [copyRanges]);

  // ---- 列セット ----

  const saveColumnSet = useCallback(async () => {
    const s = snapRef.current;
    if (s === null) return;
    if (!s.hasPriority) {
      await message("優先列が設定されていません。\n「列の並び…」で列を選んでから保存してください。", {
        title: "列セットを保存",
        kind: "info",
      });
      return;
    }
    setDialog("saveSet");
  }, []);

  const finishSaveSet = useCallback(
    async (text: string | null) => {
      setDialog(null);
      const name = text?.trim() ?? "";
      if (!name) return;
      if (await invoke<boolean>("set_name_conflicts", { name })) {
        const yes = await ask(`「${name}」は既にあります。今の並びで上書きしますか？`, {
          title: "列セットを保存",
          kind: "warning",
        });
        if (!yes) return;
      }
      await run({ kind: "saveColumnSet", name });
    },
    [run],
  );

  // ---- 編集のダイアログ ----

  const openEditor = useCallback(
    async (kind: EditorKind) => {
      await flushFilter();
      document.body.style.cursor = "wait";
      try {
        const data = await dialogData(kind === "settings");
        // 変化率の計算は初回だけ時間がかかる（Python 版と同じく、開く前に済ませる）
        const rates = kind === "exclude" ? await changeRates() : [];
        setDialogInfo({ data, rates });
        setDialog(kind);
      } catch (error) {
        flash.flash(`開けませんでした: ${String(error)}`, 8000);
      } finally {
        document.body.style.cursor = "";
      }
    },
    [flushFilter, flash.flash],
  );

  const closeEditor = useCallback(() => {
    setDialog(null);
    setDialogInfo(null);
  }, []);

  /** インポート／エクスポートで使ったフォルダを覚える（変わったときだけ）。 */
  const rememberFolder = useCallback(
    async (folder: string, before: string) => {
      if (folder && folder !== before) await run({ kind: "setSetsFileFolder", folder });
    },
    [run],
  );

  // ---- 働き（キー・メニュー・ツールバー） ----

  /** 今のセルの行（なければいちばん上に見えている行）。 */
  const currentRow = () => selectionRef.current.current?.cell[1] ?? visible.current.y;

  const command = useCallback(
    (c: Command) => {
      const s = snapRef.current;
      if (s === null) return;
      if (c.startsWith("set:")) {
        void run({ kind: "applyColumnSet", index: Number(c.slice(4)) });
        return;
      }
      switch (c) {
        case "open":
          void chooseFolder();
          break;
        case "reload":
          if (s.folder !== null) void run({ kind: "reload" });
          break;
        case "quit":
          void invoke("quit");
          break;
        case "zoomIn":
          changeFontSize(fontSizeRef.current + 1);
          break;
        case "zoomOut":
          changeFontSize(fontSizeRef.current - 1);
          break;
        case "focusFilter":
          filterRef.current?.focus();
          filterRef.current?.select();
          break;
        case "focusJump":
          jumpRef.current?.focus();
          jumpRef.current?.select();
          break;
        case "changeFilter":
          void run({ kind: "setChangeFilter", on: !s.changeFilter });
          break;
        case "changeHighlight":
          void run({ kind: "setChangeHighlight", on: !s.changeHighlight });
          break;
        case "aux":
          void run({ kind: "setAuxInsert", on: !s.auxOn });
          break;
        case "combined":
          void run({ kind: "setCombined", on: !s.combinedOn });
          break;
        case "onlyPriority":
          void run({ kind: "setOnlyPriority", on: !s.onlyPriority });
          break;
        case "nextTab":
        case "prevTab":
          void run({ kind: "stepTab", step: c === "nextTab" ? 1 : -1, row: currentRow() });
          break;
        case "setNone":
          void run({ kind: "clearPriority" });
          break;
        case "shortcuts":
          setDialog("shortcuts");
          break;
        case "settings":
          void openEditor("settings");
          break;
        case "editColumns":
          if (s.table !== null) void openEditor("columns");
          break;
        case "manageSets":
          void openEditor("sets");
          break;
        case "editExclude":
          void openEditor("exclude");
          break;
        case "colorRules":
          void openEditor("rules");
          break;
      }
    },
    [run, chooseFolder, changeFontSize, openEditor],
  );

  const menu = useCallback(
    (id: string) => {
      const found = commandOfMenu(id);
      if (found !== null) {
        command(found);
        return;
      }
      const s = snapRef.current;
      const target = context.current;
      switch (id) {
        case "zoom_reset":
          changeFontSize(DEFAULT_FONT_SIZE);
          break;
        case "save_set":
          void saveColumnSet();
          break;
        case "clear_colors":
          void run({ kind: "clearManualColors" });
          break;
        case "import_pattern":
          void choosePattern();
          break;
        case "clear_pattern":
          void run({ kind: "clearTestPattern" });
          break;
        case "open_settings_file":
          void invoke("open_settings_file").catch((e) => flash.flash(`開けませんでした: ${String(e)}`, 5000));
          break;
        case "reload_settings_file":
          void run({ kind: "reloadSettingsFile" });
          break;
        case "ctx_priority_toggle":
          void run({ kind: "togglePriority", column: target.column });
          break;
        case "ctx_priority_none":
          void run({ kind: "setPriority", names: [] });
          break;
        case "ctx_copy_cell":
          if (target.cell) void copyRanges([[target.cell[1], target.cell[1], target.cell[0], target.cell[0]]]);
          break;
        case "ctx_copy_selection":
          void copySelection();
          break;
        case "ctx_color_last":
          if (s?.lastRowColor) void run({ kind: "colorRows", rows: target.rows, color: s.lastRowColor });
          break;
        case "ctx_color_choose":
          setDialog("color");
          break;
        case "ctx_color_remove":
          void run({ kind: "colorRows", rows: target.rows, color: null });
          break;
        case "ctx_color_only":
          void run({ kind: "colorFilterFromRows", rows: target.rows });
          break;
        case "ctx_color_all":
        case "color_filter_off":
          void run({ kind: "setColorFilter", colors: null });
          break;
        case "color_filter":
          setColorOpen(true);
          break;
      }
    },
    [command, changeFontSize, saveColumnSet, run, choosePattern, copyRanges, copySelection, flash.flash],
  );

  useEffect(() => {
    const unlistenMenu = listen<string>("menu", (event) => menu(event.payload));
    // Alt だけを押して離したら、Windows と同じくメニューバーを選ぶ
    let altAlone = false;
    const onKey = (event: KeyboardEvent) => {
      altAlone = event.key === "Alt" && !event.repeat;
      if (dialogRef.current !== null) return; // 小さな窓が出ている間は、その窓がキーを受ける
      const letter = menuKeyOf(event);
      const found = commandOf(event);
      if (letter === null && found === null) return;
      event.preventDefault();
      event.stopPropagation();
      if (letter !== null) void invoke("open_menu", { key: letter });
      else if (found !== null) command(found);
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.key === "Alt" && altAlone && dialogRef.current === null) {
        event.preventDefault();
        void invoke("open_menu", { key: "" });
      }
      altAlone = false;
    };
    // Ctrl+ホイールで文字の大きさを変える（表のスクロールはしない）
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      event.stopPropagation();
      if (event.deltaY !== 0) command(event.deltaY < 0 ? "zoomIn" : "zoomOut");
    };
    // WebView の右クリックのメニュー（戻る・再読み込みなど）は出さない
    const onContextMenu = (event: MouseEvent) => {
      const target = event.target as HTMLElement;
      if (!target.closest("input")) event.preventDefault();
    };
    const onMouseDown = () => (altAlone = false);
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("keyup", onKeyUp, true);
    window.addEventListener("wheel", onWheel, { capture: true, passive: false });
    window.addEventListener("mousedown", onMouseDown, true);
    window.addEventListener("contextmenu", onContextMenu);
    return () => {
      void unlistenMenu.then((f) => f());
      window.removeEventListener("keydown", onKey, true);
      window.removeEventListener("keyup", onKeyUp, true);
      window.removeEventListener("mousedown", onMouseDown, true);
      window.removeEventListener("wheel", onWheel, true);
      window.removeEventListener("contextmenu", onContextMenu);
    };
  }, [menu, command]);

  // ---- 起動・テーマ・ドロップ・裏の知らせ ----

  useEffect(() => {
    void invoke<Startup>("startup").then((info) => {
      setStartup(info);
      setThemeKey(info.theme);
      if (info.fontSize !== null) setFontSize(info.fontSize);
      fontSizeRef.current = info.fontSize ?? DEFAULT_FONT_SIZE;
      applySnapshot(info.snapshot);
      const path = info.args.find((a) => !a.startsWith("--"));
      const ops = info.args.includes("--bench-ops");
      if ((ops || info.args.includes("--bench")) && path) bench.current = { file: path, started: performance.now(), ops };
      if (path) void run({ kind: "openPath", path });
    });
    const unlistenTheme = listen<ThemeKey>("theme", (event) => setThemeKey(event.payload));
    const unlistenSession = listen<Snapshot>("session", (event) => applySnapshot(event.payload));
    const unlistenProgress = listen<{ done: number; total: number }>("combine-progress", (event) =>
      setProgress(event.payload),
    );
    const unlistenDrop = getCurrentWebview().onDragDropEvent((event) => {
      if (event.payload.type !== "drop") return;
      const paths = event.payload.paths;
      // xlsm は試験パターンとして取り込む（入っているフォルダは開かない）
      const pattern = paths.find((p) => p.toLowerCase().endsWith(PATTERN_SUFFIX));
      if (pattern) void run({ kind: "importTestPattern", path: pattern, remember: false });
      else if (paths.length > 0) void run({ kind: "openPath", path: paths[0] });
    });
    return () => {
      void unlistenTheme.then((f) => f());
      void unlistenSession.then((f) => f());
      void unlistenProgress.then((f) => f());
      void unlistenDrop.then((f) => f());
    };
    // 起動のときに 1 回だけ
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---- 表のセル ----

  const viewPointer = table?.key.split(":")[0] ?? "";
  const cacheRef = useRef<{ cache: TileCache; key: string; pointer: string; rows: number; columns: number } | null>(null);
  const cache = useMemo(() => {
    const old = cacheRef.current;
    old?.cache.dispose();
    if (table === null) {
      cacheRef.current = null;
      return null;
    }
    const fetchTile = (row: number, rows: number, column: number, columns: number) =>
      invoke<Tile>("get_tile", { key: table.key, row, rows, column, columns });
    // 同じ表で中身だけ変わった（色をつけたなど）なら、届くまでは前の中身を出す
    const same =
      old !== null && old.pointer === viewPointer && old.rows === table.rowCount && old.columns === table.columns.length;
    const created = new TileCache(
      table.rowCount,
      table.columns.length,
      fetchTile,
      (region) => {
        const cells: { cell: Item }[] = [];
        for (let r = region.y; r < region.y + region.height; r++) {
          if (region.x === 0) cells.push({ cell: [0, r] });
          for (let c = region.x; c < region.x + region.width; c++) cells.push({ cell: [c + LABEL, r] });
        }
        gridRef.current?.updateCells(cells);
      },
      same ? old.cache : null,
    );
    cacheRef.current = { cache: created, key: table.key, pointer: viewPointer, rows: table.rowCount, columns: table.columns.length };
    return created;
    // 鍵が同じなら同じ中身
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [table?.key, table?.rowCount, table?.columns.length]);

  // 表が替わったら選択を外す。同じ表でも行・列の数が変わったら外す
  const shape = `${viewPointer}:${table?.rowCount}:${table?.columns.length}`;
  useEffect(() => {
    selectionRef.current = emptySelection();
    setSelection(emptySelection());
  }, [shape]);

  // 列幅: 覚えていればその幅、なければ見出しと先頭の行から決める
  const columnsSignature = table?.columns.map(widthKey).join("\u0002") ?? "";
  useEffect(() => {
    if (table === null) {
      setWidths([]);
      return;
    }
    let store = widthStore.current.get(stateKey);
    if (store === undefined) {
      store = new Map();
      widthStore.current.set(stateKey, store);
    }
    const names = table.columns.map(widthKey);
    const known = names.map((n) => store.get(n));
    setWidths(known.map((w) => w ?? 100));
    if (known.every((w) => w !== undefined)) return;
    let cancelled = false;
    invoke<string[]>("column_samples", { key: table.key }).then(
      (samples) => {
        if (cancelled) return;
        const measure = measurer(fontPx(fontSizeRef.current));
        table.columns.forEach((c, i) => {
          if (!store.has(names[i])) store.set(names[i], estimateWidth(measure, [c.japanese, c.name], samples[i] ?? ""));
        });
        setWidths(names.map((n) => store.get(n) ?? 100));
      },
      () => {}, // 表が替わった（次の表で決め直す）
    );
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stateKey, columnsSignature]);

  // タブを移ったら、そのタブで見ていた位置に戻す
  useEffect(() => {
    if (table === null) return;
    const saved = scrollStore.current.get(stateKey) ?? { x: 0, y: 0 };
    restoring.current = true;
    const frame = requestAnimationFrame(() => {
      gridRef.current?.scrollTo(Math.max(saved.x, LABEL), saved.y, "both", 0, 0, { hAlign: "start", vAlign: "start" });
      restoring.current = false;
    });
    return () => cancelAnimationFrame(frame);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stateKey, viewPointer === ""]);

  // つなげた表では、今のセルの行がどのファイルの何行目かを出す
  const currentCellRow = selection.current?.cell[1];
  useEffect(() => {
    if (!snap?.combinedOn || table === null || currentCellRow === undefined) {
      setLocationText("");
      return;
    }
    void invoke<string>("location", { row: currentCellRow }).then(setLocationText);
  }, [snap?.combinedOn, table?.key, currentCellRow]);

  const labelWidth = useMemo(() => {
    const digits = String(Math.max(1, table?.rowCount ?? 1)).length + 1;
    return Math.ceil(measurer(px)(`補${"9".repeat(digits)}`)) + 16;
  }, [px, table?.rowCount]);

  const columns = useMemo<GridColumn[]>(() => {
    if (table === null) return [];
    return [
      { id: "label", title: "", width: labelWidth },
      ...table.columns.map((c, i) => ({ id: `c${i}`, title: c.name, width: widths[i] ?? 100 })),
    ];
  }, [table, widths, labelWidth]);

  const colors = useMemo(() => {
    const i = dark ? 1 : 0;
    return { absent: ABSENT_COLORS[i], aux: AUX_ROW_COLORS[i], changed: CHANGED_COLORS[i] };
  }, [dark]);

  const getCellContent = useCallback(
    ([column, row]: Item): GridCell => {
      if (column === 0) {
        const info = cache?.row(row);
        return {
          kind: GridCellKind.Text,
          data: info?.label ?? "",
          displayData: info?.label ?? "",
          allowOverlay: false,
          contentAlign: "center",
          themeOverride: { bgCell: theme.bgHeader ?? "#f7f7f8", textDark: theme.textHeader ?? "#313139" },
        };
      }
      const found = cache?.cell(column - LABEL, row);
      if (found === undefined) {
        loadingCells.current++;
        return { kind: GridCellKind.Loading, allowOverlay: false };
      }
      // その行にない列 ＞ 補助の行 ＞ 行の色
      const background = found.absent ? colors.absent : found.aux ? colors.aux : (found.color?.[0] ?? null);
      const text = found.absent || found.aux ? textColorFor(background!) : (found.color?.[1] ?? null);
      return {
        kind: GridCellKind.Text,
        data: found.text,
        displayData: found.text,
        allowOverlay: false,
        contentAlign: found.numeric ? "right" : "left",
        themeOverride:
          background !== null || found.changed
            ? {
                ...(background !== null ? { bgCell: background, textDark: text! } : {}),
                ...(found.changed ? { baseFontStyle: `bold ${px}px` } : {}),
              }
            : undefined,
      };
    },
    [cache, colors, theme, px],
  );

  // 上の行から変わったセルは、太字・下線にして細い枠で囲む（背景色は行の色に使うので変えない）
  const drawCell = useCallback<DrawCellCallback>(
    (args, drawContent) => {
      drawContent();
      const { ctx, rect, col, row, cell } = args;
      if (col < LABEL || cell.kind !== GridCellKind.Text) return;
      const found = cache?.cell(col - LABEL, row);
      if (!found?.changed) return;
      ctx.save();
      ctx.strokeStyle = colors.changed;
      ctx.lineWidth = 1;
      ctx.strokeRect(rect.x + 0.5, rect.y + 0.5, rect.width - 1, rect.height - 1);
      // 下線（文字の幅だけ）
      ctx.font = `bold ${px}px ${FONT_FAMILY}`;
      const textWidth = Math.min(ctx.measureText(found.text.split("\n")[0]).width, rect.width - 12);
      const left = found.numeric ? rect.x + rect.width - 6 - textWidth : rect.x + 6;
      const y = Math.round(rect.y + rect.height / 2 + px * 0.6) + 0.5;
      ctx.strokeStyle = found.absent || found.aux ? textColorFor(found.absent ? colors.absent : colors.aux) : (found.color?.[1] ?? theme.textDark ?? "#000");
      ctx.beginPath();
      ctx.moveTo(left, y);
      ctx.lineTo(left + textWidth, y);
      ctx.stroke();
      ctx.restore();
    },
    [cache, colors, px, theme],
  );

  // 見出しは日本語名があれば 2 段（上：日本語名、下：列名）
  const drawHeader = useCallback<DrawHeaderCallback>(
    (args) => {
      const { ctx, rect, theme: t, columnIndex, isSelected, hoverAmount } = args;
      ctx.fillStyle = isSelected ? t.accentColor : hoverAmount > 0 ? t.bgHeaderHovered : t.bgHeader;
      ctx.fillRect(rect.x, rect.y, rect.width, rect.height);
      if (columnIndex < LABEL) return;
      const info = table?.columns[columnIndex - LABEL];
      ctx.save();
      ctx.beginPath();
      ctx.rect(rect.x + 2, rect.y, rect.width - 4, rect.height);
      ctx.clip();
      ctx.textBaseline = "middle";
      ctx.font = `${px}px ${FONT_FAMILY}`;
      ctx.fillStyle = isSelected ? t.accentFg : t.textHeader;
      const left = rect.x + 6;
      if (table?.hasNames) {
        ctx.fillText(info?.japanese ?? "", left, rect.y + rect.height * 0.3);
        ctx.fillText(info?.name ?? "", left, rect.y + rect.height * 0.72);
      } else {
        ctx.fillText(info?.name ?? "", left, rect.y + rect.height / 2);
      }
      ctx.restore();
    },
    [table, px],
  );

  // ---- ツールチップ ----

  const tooltipTimer = useRef<number | undefined>(undefined);
  const onItemHovered = useCallback(
    (args: GridMouseEventArgs) => {
      window.clearTimeout(tooltipTimer.current);
      setTooltip(null);
      let text: string | null | undefined = null;
      if (args.kind === "header" && args.location[0] >= LABEL) {
        text = table?.columns[args.location[0] - LABEL]?.tooltip;
      } else if (args.kind === "cell") {
        const [column, row] = args.location;
        if (column === 0) text = cache?.row(row)?.tooltip;
        else {
          const found = cache?.cell(column - LABEL, row);
          if (found && needsTooltip(found.text)) text = found.text;
        }
      }
      if (!text || args.kind === "out-of-bounds") return;
      const shown = text;
      const { bounds } = args;
      tooltipTimer.current = window.setTimeout(
        () => setTooltip({ text: shown, x: bounds.x + 8, y: bounds.y + bounds.height + 4 }),
        TOOLTIP_DELAY_MS,
      );
    },
    [table, cache],
  );

  // ---- 計測モード ----
  // 開いて見えているセルが全部届くまでの時間を測り、スクロールして測る

  /** 今の表の、見えているセルが全部描かれるまで待つ（全部つなげている間も待つ）。 */
  const waitShown = useCallback(
    () =>
      new Promise<void>((resolve) => {
        let frames = 0;
        const check = () => {
          frames++;
          loadingCells.current = 0;
          gridRef.current?.updateCells([]);
          requestAnimationFrame(() => {
            const s = snapRef.current;
            const current = cacheRef.current;
            const ready =
              s !== null &&
              !s.combining &&
              (s.table === null ||
                (current !== null &&
                  current.key === s.table.key &&
                  // 表はあるのにまだ 1 枚も届いていなければ、表がまだ描かれていない
                  (current.cache.loadedTiles > 0 || s.table.rowCount === 0 || s.table.columns.length === 0) &&
                  !current.cache.busy &&
                  loadingCells.current === 0));
            if ((!ready || frames < 1) && frames < 20000) check();
            else resolve();
          });
        };
        requestAnimationFrame(check);
      }),
    [],
  );

  useEffect(() => {
    const started = bench.current;
    if (table === null || started === null || widths.length === 0) return;
    bench.current = null;
    if (started.ops) {
      void waitShown().then(async () => {
        log(JSON.stringify({ name: "first", epoch: Date.now() }));
        await runOps({ run, waitShown, snapshot: () => snapRef.current, log });
      });
      return;
    }
    let frames = 0;
    const check = () => {
      frames++;
      loadingCells.current = 0;
      gridRef.current?.updateCells([]);
      requestAnimationFrame(() => {
        if (loadingCells.current > 0 && frames < 600) {
          check();
          return;
        }
        log(`bench 表示まで ${(performance.now() - started.started).toFixed(0)} ms（${table.rowCount} 行 × ${table.columns.length} 列）`);
        const scroller = document.querySelector<HTMLElement>(".dvn-scroller");
        if (scroller === null) return;
        void runBench({
          scroller,
          takeLoadingCount: () => {
            const n = loadingCells.current;
            loadingCells.current = 0;
            return n;
          },
          copySample: async () => {
            await copyRanges([[0, 2, 0, 4]]);
          },
          log,
        }).then(() => void invoke("quit"));
      });
    };
    requestAnimationFrame(check);
  }, [table, widths, copyRanges, run, waitShown]);

  // ---- 画面 ----

  if (snap === null) return <div className="app" />;
  const warnings = table?.warnings ?? [];
  const statusText = flash.text ?? table?.status ?? "";

  return (
    <div className="app">
      <Toolbar
        snapshot={snap}
        filterText={filterText}
        onFilterText={onFilterText}
        onFilterFlush={() => void flushFilter()}
        filterRef={filterRef}
        jumpRef={jumpRef}
        onJump={(text) => {
          void run({ kind: "jumpToNumber", text }).then(() => jumpRef.current?.select());
        }}
        onCommand={command}
        onExclude={(name) => void run({ kind: "setActiveExcludeSet", name })}
        colorOpen={colorOpen}
        onColorOpen={setColorOpen}
        onColorFilter={(colors) => void run({ kind: "setColorFilter", colors })}
      />
      <TabBar snapshot={snap} onSelect={(index) => void run({ kind: "selectTab", index })} />
      {warnings.length > 0 && <div className="warnings">{warnings.map((w) => `⚠ ${w}`).join("\n")}</div>}
      <div className="grid" onMouseLeave={() => setTooltip(null)}>
        {table !== null ? (
          <DataEditor
            ref={gridRef}
            columns={columns}
            rows={table.rowCount}
            getCellContent={getCellContent}
            drawCell={drawCell}
            onVisibleRegionChanged={(range) => {
              visible.current = range;
              cache?.prefetch({ ...range, x: Math.max(0, range.x - LABEL) });
              if (!restoring.current) scrollStore.current.set(stateKey, { x: range.x, y: range.y });
            }}
            freezeColumns={table.fixedCount + LABEL}
            rowMarkers="none"
            headerHeight={headerHeight(px, table.hasNames)}
            rowHeight={rowHeight(px)}
            drawHeader={drawHeader}
            theme={theme}
            smoothScrollX
            smoothScrollY
            keybindings={{ copy: false, search: false }}
            onKeyDown={(event) => {
              if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "c") {
                event.preventDefault();
                void copySelection();
              }
            }}
            gridSelection={selection}
            onGridSelectionChange={(value) => {
              const next = toRowSelection(value);
              selectionRef.current = next;
              setSelection(next);
            }}
            onColumnResize={(column, width, index) => {
              if (index < LABEL) return;
              const key = widthKey(table.columns[index - LABEL] ?? { name: column.title, aux: false });
              widthStore.current.get(stateKey)?.set(key, width);
              setWidths((w) => w.map((old, i) => (i === index - LABEL ? width : old)));
            }}
            onHeaderContextMenu={(column, event) => {
              event.preventDefault();
              if (column < LABEL) return;
              context.current = { ...context.current, column: column - LABEL };
              void invoke("popup_header_menu", { column: column - LABEL });
            }}
            onCellContextMenu={([column, row], event) => {
              event.preventDefault();
              const chosen = selectedRows(selectionRef.current);
              const rows = chosen.includes(row) ? chosen : [row];
              context.current = { rows, cell: column >= LABEL ? [column - LABEL, row] : null, column: -1 };
              const hasSelection = selectedRanges(selectionRef.current, table.rowCount, table.columns.length).length > 0;
              void invoke("popup_cell_menu", { rows, onCell: column >= LABEL, hasSelection });
            }}
            onItemHovered={onItemHovered}
            minColumnWidth={40}
            maxColumnAutoWidth={300}
            width="100%"
            height="100%"
          />
        ) : (
          <div className="placeholder">{snap.combining ? "" : snap.placeholder}</div>
        )}
        {tooltip && (
          <div className="tooltip" style={{ left: tooltip.x, top: tooltip.y }}>
            {tooltip.text}
          </div>
        )}
      </div>
      <div className="status">
        <span className="status-text">{statusText}</span>
        {locationText && <span className="location">{locationText}</span>}
      </div>
      {dialog === "saveSet" && (
        <TextPrompt
          title="列セットを保存"
          label={`今の優先列: ${snap.priorityText}\n\nセットの名前:`}
          initial={snap.defaultSetName}
          onDone={(text) => void finishSaveSet(text)}
        />
      )}
      {dialog === "shortcuts" && <ShortcutsDialog onClose={() => setDialog(null)} />}
      {dialog === "color" && (
        <ColorDialog
          title="行の色を選ぶ"
          initial={snap.lastRowColor ?? DEFAULT_ROW_COLOR}
          onDone={(color) => {
            setDialog(null);
            if (color !== null) void run({ kind: "colorRows", rows: context.current.rows, color });
          }}
        />
      )}
      {dialog === "columns" && dialogInfo && (
        <PriorityDialog
          data={dialogInfo.data}
          onDone={(names) => {
            closeEditor();
            if (names !== null) void run({ kind: "setPriority", names });
          }}
        />
      )}
      {dialog === "sets" && dialogInfo && (
        <ColumnSetsDialog
          data={dialogInfo.data}
          onDone={(sets, folder) => {
            const before = dialogInfo.data.setsFileFolder;
            closeEditor();
            void rememberFolder(folder, before).then(() => {
              if (sets !== null) void run({ kind: "setColumnSets", sets });
            });
          }}
        />
      )}
      {dialog === "exclude" && dialogInfo && (
        <ExcludeDialog
          data={dialogInfo.data}
          rates={dialogInfo.rates}
          onDone={(result) => {
            const before = dialogInfo.data.setsFileFolder;
            closeEditor();
            if (result === null) return;
            void rememberFolder(result.folder, before).then(() =>
              run({ kind: "setExcludeSets", sets: result.sets, active: result.active }),
            );
          }}
        />
      )}
      {dialog === "rules" && dialogInfo && (
        <ColorRulesDialog
          data={dialogInfo.data}
          onDone={(rules) => {
            closeEditor();
            if (rules !== null) void run({ kind: "setColorRules", rules });
          }}
        />
      )}
      {dialog === "settings" && dialogInfo && startup && (
        <SettingsDialog
          data={dialogInfo.data}
          fontSize={fontSize}
          defaultFontSize={DEFAULT_FONT_SIZE}
          minFontSize={startup.minFontSize}
          maxFontSize={startup.maxFontSize}
          theme={themeKey}
          onDone={(result, folder) => {
            const before = dialogInfo.data.setsFileFolder;
            closeEditor();
            void rememberFolder(folder, before).then(() => {
              if (result === null) return;
              changeFontSize(result.fontSize);
              if (result.theme !== themeKey) void invoke("set_theme", { theme: result.theme });
              void run({ kind: "applySettings", change: result.change });
            });
          }}
        />
      )}
      {snap.combining && (
        <CombineProgress
          done={progress.done}
          total={progress.total}
          onCancel={() => void run({ kind: "cancelCombine" })}
        />
      )}
    </div>
  );
}
