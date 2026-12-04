// CSV ビューア（Rust 版）の画面。今は CSV を 1 つ開いて見る（フォルダとタブはこのあと足す）。
import {
  CompactSelection,
  DataEditor,
  type DataEditorRef,
  type DrawHeaderCallback,
  type GridCell,
  GridCellKind,
  type GridColumn,
  type GridSelection,
  type Item,
  type Theme,
} from "@glideapps/glide-data-grid";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { message, open } from "@tauri-apps/plugin-dialog";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { runBench } from "./bench";
import { type Action, actionOf, menuKeyOf } from "./keys";
import {
  clampFontSize,
  DEFAULT_FONT_SIZE,
  estimateWidth,
  FONT_FAMILY,
  fontPx,
  headerHeight,
  rowHeight,
  scaleWidths,
  statusText,
} from "./layout";
import { type Tile, TileCache } from "./tiles";

const APP_TITLE = "CSVビュアー";
const PLACEHOLDER =
  "「ファイルを開く…」（Ctrl+O）を押すか、\nCSV ファイルをこのウィンドウにドラッグ＆ドロップしてください。";

type ThemeKey = "auto" | "light" | "dark";

interface Startup {
  args: string[];
  theme: ThemeKey;
  fontSize: number | null;
  minFontSize: number;
  maxFontSize: number;
  problem: string;
  settingsPath: string;
}

interface ColumnInfo {
  name: string;
  japanese: string;
}

interface Opened {
  id: number;
  path: string;
  fileName: string;
  rowCount: number;
  columns: ColumnInfo[];
  fixedCount: number;
  hasNames: boolean;
  encoding: string;
  delimiter: string;
  warnings: string[];
  loadMs: number;
}

const log = (text: string) => void invoke("log", { message: text });
const emptySelection = (): GridSelection => ({ columns: CompactSelection.empty(), rows: CompactSelection.empty() });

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
function useStatus() {
  const [base, setBase] = useState("");
  const [flashText, setFlashText] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const flash = useCallback((text: string, ms: number) => {
    window.clearTimeout(timer.current);
    setFlashText(text.replace(/\s*\n\s*/g, " ")); // ステータスバーは 1 行
    timer.current = window.setTimeout(() => setFlashText(null), ms);
  }, []);
  return { text: flashText ?? base, setBase, flash };
}

/** 文字列の幅を測る（列幅を決めるため）。 */
function measurer(px: number): (text: string) => number {
  const context = document.createElement("canvas").getContext("2d")!;
  context.font = `${px}px ${FONT_FAMILY}`;
  return (text) => context.measureText(text).width;
}

export function App() {
  const [startup, setStartup] = useState<Startup | null>(null);
  const [themeKey, setThemeKey] = useState<ThemeKey>("auto");
  const systemDark = useSystemDark();
  const dark = themeKey === "dark" || (themeKey === "auto" && systemDark);
  const [fontSize, setFontSize] = useState(DEFAULT_FONT_SIZE);
  const [opened, setOpened] = useState<Opened | null>(null);
  const [widths, setWidths] = useState<number[]>([]);
  const [selection, setSelection] = useState<GridSelection>(emptySelection);
  const status = useStatus();
  const gridRef = useRef<DataEditorRef>(null);
  const loadingCells = useRef(0);
  const bench = useRef(false);

  const px = fontPx(fontSize);
  const theme = useMemo(() => gridTheme(dark, px), [dark, px]);

  useEffect(() => {
    document.body.dataset.theme = dark ? "dark" : "light";
  }, [dark]);

  const cache = useMemo(() => {
    if (opened === null) return null;
    const fetchTile = (row: number, rows: number, column: number, columns: number) =>
      invoke<Tile>("get_tile", { id: opened.id, row, rows, column, columns });
    return new TileCache(opened.rowCount, opened.columns.length, fetchTile, (region) => {
      const cells: { cell: Item }[] = [];
      for (let r = region.y; r < region.y + region.height; r++) {
        for (let c = region.x; c < region.x + region.width; c++) cells.push({ cell: [c, r] });
      }
      gridRef.current?.updateCells(cells);
    });
  }, [opened]);
  useEffect(() => () => cache?.dispose(), [cache]);

  // ---- ファイルを開く ----

  const openedRef = useRef(opened);
  openedRef.current = opened;
  const fontSizeRef = useRef(fontSize);
  fontSizeRef.current = fontSize;

  const openPath = useCallback(
    async (path: string) => {
      status.setBase(`読み込み中: ${path}`);
      document.body.style.cursor = "wait";
      try {
        const result = await invoke<Opened>("open_file", { path });
        const samples = await invoke<string[]>("column_samples", { id: result.id });
        const measure = measurer(fontPx(fontSizeRef.current));
        setWidths(result.columns.map((c, i) => estimateWidth(measure, [c.japanese, c.name], samples[i])));
        const previous = openedRef.current;
        if (previous !== null) void invoke("close_table", { id: previous.id });
        setSelection(emptySelection());
        setOpened(result);
        status.setBase(
          statusText({
            fileName: result.fileName,
            rowCount: result.rowCount,
            columnCount: result.columns.length,
            encoding: result.encoding,
            delimiter: result.delimiter,
          }),
        );
        void getCurrentWindow().setTitle(`${APP_TITLE} - ${result.path}`);
        log(`open: ${result.path} ${result.rowCount} 行 × ${result.columns.length} 列 読み込み ${result.loadMs.toFixed(0)} ms`);
      } catch (error) {
        status.setBase("");
        status.flash(`開けませんでした: ${String(error)}`, 8000);
      } finally {
        document.body.style.cursor = "";
      }
    },
    [status.setBase, status.flash],
  );

  const chooseFile = useCallback(async () => {
    const path = await open({
      filters: [
        { name: "CSV", extensions: ["csv"] },
        { name: "すべてのファイル", extensions: ["*"] },
      ],
    });
    if (typeof path === "string") void openPath(path);
  }, [openPath]);

  // ---- 文字サイズ ----

  const changeFontSize = useCallback(
    (size: number) => {
      if (startup === null) return;
      const next = clampFontSize(size, startup.minFontSize, startup.maxFontSize);
      const old = fontSizeRef.current;
      if (next === old) return;
      setWidths((w) => scaleWidths(w, fontPx(next) / fontPx(old)));
      setFontSize(next);
      void invoke("set_font_size", { size: next });
      status.flash(`文字サイズ: ${next} pt`, 2000);
    },
    [startup, status.flash],
  );

  // ---- メニュー・キー ----

  const run = useCallback(
    (action: Action | "zoomReset") => {
      if (action === "open") void chooseFile();
      else if (action === "quit") void invoke("quit");
      else if (action === "zoomIn") changeFontSize(fontSizeRef.current + 1);
      else if (action === "zoomOut") changeFontSize(fontSizeRef.current - 1);
      else if (action === "zoomReset") changeFontSize(DEFAULT_FONT_SIZE);
    },
    [chooseFile, changeFontSize],
  );

  useEffect(() => {
    const menuActions: Record<string, Action | "zoomReset"> = {
      open: "open",
      quit: "quit",
      zoom_in: "zoomIn",
      zoom_out: "zoomOut",
      zoom_reset: "zoomReset",
    };
    const unlistenMenu = listen<string>("menu", (event) => {
      const action = menuActions[event.payload];
      if (action) run(action);
    });
    // Alt だけを押して離したら、Windows と同じくメニューバーを選ぶ
    let altAlone = false;
    const onKey = (event: KeyboardEvent) => {
      altAlone = event.key === "Alt" && !event.repeat;
      const letter = menuKeyOf(event);
      const action = actionOf(event);
      if (letter === null && action === null) return;
      event.preventDefault();
      event.stopPropagation();
      if (letter !== null) void invoke("open_menu", { key: letter });
      else if (action !== null) run(action);
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.key === "Alt" && altAlone) {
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
      if (event.deltaY !== 0) run(event.deltaY < 0 ? "zoomIn" : "zoomOut");
    };
    // WebView の右クリックのメニュー（戻る・再読み込みなど）は出さない
    const onContextMenu = (event: MouseEvent) => event.preventDefault();
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("keyup", onKeyUp, true);
    window.addEventListener("wheel", onWheel, { capture: true, passive: false });
    const onMouseDown = () => (altAlone = false);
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
  }, [run]);

  // ---- 起動・テーマ・ドロップ ----

  useEffect(() => {
    void invoke<Startup>("startup").then((info) => {
      setStartup(info);
      setThemeKey(info.theme);
      if (info.fontSize !== null) setFontSize(info.fontSize);
      fontSizeRef.current = info.fontSize ?? DEFAULT_FONT_SIZE;
      if (info.problem) {
        status.flash(info.problem, 15000);
        void message(info.problem, { title: "設定ファイル", kind: "warning" });
      }
      bench.current = info.args.includes("--bench");
      const path = info.args.find((a) => !a.startsWith("--"));
      if (path) void openPath(path);
    });
    const unlistenTheme = listen<ThemeKey>("theme", (event) => setThemeKey(event.payload));
    const unlistenDrop = getCurrentWebview().onDragDropEvent((event) => {
      if (event.payload.type !== "drop") return;
      const csv = event.payload.paths.find((p) => p.toLowerCase().endsWith(".csv"));
      if (csv) void openPath(csv);
      else status.flash("CSV ファイルをドロップしてください", 4000);
    });
    return () => {
      void unlistenTheme.then((f) => f());
      void unlistenDrop.then((f) => f());
    };
  }, [openPath, status.flash]);

  // ---- コピー ----

  const selectionRef = useRef(selection);
  selectionRef.current = selection;

  /** 選んだ範囲（行・列を丸ごと選んだときも）を Rust でタブ区切りにしてクリップボードへ。 */
  const copySelection = useCallback(async () => {
    const table = openedRef.current;
    if (table === null) return;
    const sel = selectionRef.current;
    let region: { x: number; y: number; width: number; height: number } | undefined = sel.current?.range;
    if (sel.rows.length > 0) {
      const first = sel.rows.first()!;
      region = { x: 0, y: first, width: table.columns.length, height: sel.rows.last()! - first + 1 };
    } else if (sel.columns.length > 0) {
      const first = sel.columns.first()!;
      region = { x: first, y: 0, width: sel.columns.last()! - first + 1, height: table.rowCount };
    }
    if (region === undefined) return;
    try {
      const count = await invoke<number>("copy_region", {
        id: table.id,
        row: region.y,
        rows: region.height,
        column: region.x,
        columns: region.width,
      });
      log(`copy: ${count} セル`);
    } catch (error) {
      status.flash(`コピーできませんでした: ${String(error)}`, 5000);
    }
  }, [status.flash]);

  // ---- 表 ----

  const columns = useMemo<GridColumn[]>(
    () => opened?.columns.map((c, i) => ({ id: String(i), title: c.name, width: widths[i] ?? 100 })) ?? [],
    [opened, widths],
  );

  const getCellContent = useCallback(
    ([column, row]: Item): GridCell => {
      const found = cache?.cell(column, row);
      if (found === undefined) {
        loadingCells.current++;
        return { kind: GridCellKind.Loading, allowOverlay: false };
      }
      return {
        kind: GridCellKind.Text,
        data: found.text,
        displayData: found.text,
        allowOverlay: false,
        contentAlign: found.numeric ? "right" : "left",
        themeOverride: found.color ? { bgCell: found.color[0], textDark: found.color[1] } : undefined,
      };
    },
    [cache],
  );

  // 見出しは日本語名があれば 2 段（上：日本語名、下：列名）
  const drawHeader = useCallback<DrawHeaderCallback>(
    (args) => {
      const { ctx, rect, theme: t, columnIndex, isSelected, hoverAmount } = args;
      const info = opened?.columns[columnIndex];
      ctx.fillStyle = isSelected ? t.accentColor : hoverAmount > 0 ? t.bgHeaderHovered : t.bgHeader;
      ctx.fillRect(rect.x, rect.y, rect.width, rect.height);
      ctx.save();
      ctx.beginPath();
      ctx.rect(rect.x + 2, rect.y, rect.width - 4, rect.height);
      ctx.clip();
      ctx.textBaseline = "middle";
      ctx.font = `${px}px ${FONT_FAMILY}`;
      ctx.fillStyle = isSelected ? t.accentFg : t.textHeader;
      const left = rect.x + 6;
      if (opened?.hasNames) {
        ctx.fillText(info?.japanese ?? "", left, rect.y + rect.height * 0.3);
        ctx.fillText(info?.name ?? "", left, rect.y + rect.height * 0.72);
      } else {
        ctx.fillText(info?.name ?? "", left, rect.y + rect.height / 2);
      }
      ctx.restore();
    },
    [opened, px],
  );

  // 計測モード: 開いて見えているセルが全部届くまでの時間を測り、スクロールして測る
  useEffect(() => {
    if (opened === null || !bench.current) return;
    const started = performance.now();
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
        log(`bench 表示まで ${(performance.now() - started + opened.loadMs).toFixed(0)} ms（読み込み ${opened.loadMs.toFixed(0)} ms）`);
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
            const chosen: GridSelection = {
              current: { cell: [0, 0], range: { x: 0, y: 0, width: 5, height: 3 }, rangeStack: [] },
              ...emptySelection(),
            };
            selectionRef.current = chosen;
            setSelection(chosen);
            await copySelection();
          },
          log,
        }).then(() => void invoke("quit"));
      });
    };
    requestAnimationFrame(check);
  }, [opened, copySelection]);

  const warnings = opened?.warnings ?? [];

  return (
    <div className="app">
      {warnings.length > 0 && <div className="warnings">{warnings.map((w) => `⚠ ${w}`).join("\n")}</div>}
      <div className="grid">
        {opened ? (
          <DataEditor
            ref={gridRef}
            columns={columns}
            rows={opened.rowCount}
            getCellContent={getCellContent}
            onVisibleRegionChanged={(range) => cache?.prefetch(range)}
            freezeColumns={opened.fixedCount}
            rowMarkers="number"
            headerHeight={headerHeight(px, opened.hasNames)}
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
              selectionRef.current = value;
              setSelection(value);
            }}
            onColumnResize={(_column, width, index) =>
              setWidths((w) => w.map((old, i) => (i === index ? width : old)))
            }
            minColumnWidth={40}
            maxColumnAutoWidth={300}
            width="100%"
            height="100%"
          />
        ) : (
          <div className="placeholder">{PLACEHOLDER}</div>
        )}
      </div>
      <div className="status">{status.text}</div>
    </div>
  );
}
