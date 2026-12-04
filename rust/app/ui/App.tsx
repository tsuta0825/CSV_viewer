// 試作: CSV を 1 つ開いて Glide Data Grid で表示する。計測モード（--bench）では自動でスクロールして速さを測る。
import {
  DataEditor,
  type DataEditorRef,
  type DrawHeaderCallback,
  type GridCell,
  GridCellKind,
  type GridColumn,
  CompactSelection,
  type GridSelection,
  type Item,
  type Theme,
} from "@glideapps/glide-data-grid";
import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { TileCache } from "./tiles";

interface Opened {
  id: number;
  path: string;
  rowCount: number;
  columns: string[];
  japanese: string[];
  numeric: boolean[];
  encoding: string;
  warnings: string[];
  loadMs: number;
  changeMs: number;
}

const FIXED_COLUMNS = 3;
const log = (message: string) => void invoke("log", { message });

function useDark(): boolean {
  const query = useMemo(() => window.matchMedia("(prefers-color-scheme: dark)"), []);
  const [dark, setDark] = useState(query.matches);
  useEffect(() => {
    const listener = () => setDark(query.matches);
    query.addEventListener("change", listener);
    return () => query.removeEventListener("change", listener);
  }, [query]);
  return dark;
}

const LIGHT: Partial<Theme> = {
  fontFamily: '"Yu Gothic UI", "Meiryo UI", sans-serif',
  baseFontStyle: "13px",
  headerFontStyle: "600 13px",
};
const DARK: Partial<Theme> = {
  ...LIGHT,
  bgCell: "#1f1f1f",
  bgCellMedium: "#262626",
  bgHeader: "#2b2b2b",
  bgHeaderHasFocus: "#3a3a3a",
  bgHeaderHovered: "#353535",
  textDark: "#e6e6e6",
  textMedium: "#b0b0b0",
  textLight: "#8a8a8a",
  textHeader: "#e6e6e6",
  borderColor: "rgba(255,255,255,0.12)",
  horizontalBorderColor: "rgba(255,255,255,0.08)",
  accentLight: "rgba(80,140,255,0.25)",
};

export function App() {
  const dark = useDark();
  const [opened, setOpened] = useState<Opened | null>(null);
  const [status, setStatus] = useState("ファイルを開いてください");
  const [widths, setWidths] = useState<Record<number, number>>({});
  const [selection, setSelection] = useState<GridSelection>({
    columns: CompactSelection.empty(),
    rows: CompactSelection.empty(),
  });
  const gridRef = useRef<DataEditorRef>(null);
  const loadStarted = useRef(0);
  const bench = useRef(false);
  const peek = useRef(false);
  const selectionRef = useRef<GridSelection>({ columns: CompactSelection.empty(), rows: CompactSelection.empty() });
  const loadingCells = useRef(0);

  const cache = useMemo(() => {
    if (opened === null) return null;
    return new TileCache(opened.id, opened.rowCount, opened.columns.length, (region) => {
      const cells: { cell: Item }[] = [];
      for (let r = region.y; r < region.y + region.height; r++) {
        for (let c = region.x; c < region.x + region.width; c++) cells.push({ cell: [c, r] });
      }
      gridRef.current?.updateCells(cells);
    });
  }, [opened]);

  // 選んだ範囲を Rust でタブ区切りにしてクリップボードへ（Excel にそのまま貼れる）
  const openedRef = useRef(opened);
  openedRef.current = opened;
  const copySelection = useCallback(async () => {
    const range = selectionRef.current.current?.range;
    const id = openedRef.current?.id;
    if (range === undefined || id === undefined) return;
    try {
      const count = await invoke<number>("copy_region", {
        id,
        row: range.y,
        rows: range.height,
        column: range.x,
        columns: range.width,
      });
      log(`copy: ${count} セル`);
    } catch (error) {
      log(`copy 失敗: ${String(error)}`);
    }
  }, []);

  const openPath = useCallback(async (path: string) => {
    loadStarted.current = performance.now();
    setStatus(`読み込み中: ${path}`);
    try {
      const result = await invoke<Opened>("open_file", { path });
      setWidths({});
      setOpened(result);
    } catch (error) {
      setStatus(`開けませんでした: ${String(error)}`);
    }
  }, []);

  // 起動したときの引数: 開くファイルと、計測モード（--bench）
  useEffect(() => {
    void invoke<string[]>("startup_args").then((args) => {
      bench.current = args.includes("--bench");
      peek.current = args.includes("--peek");
      const path = args.find((a) => !a.startsWith("--"));
      if (path) void openPath(path);
    });
  }, [openPath]);

  const chooseFile = useCallback(async () => {
    const path = await open({ filters: [{ name: "CSV", extensions: ["csv"] }] });
    if (typeof path === "string") void openPath(path);
  }, [openPath]);

  const columns = useMemo<GridColumn[]>(
    () =>
      opened?.columns.map((name, i) => ({
        id: String(i),
        title: name,
        width: widths[i] ?? Math.min(220, Math.max(70, name.length * 9 + 24)),
      })) ?? [],
    [opened, widths],
  );

  const getCellContent = useCallback(
    ([column, row]: Item): GridCell => {
      const found = cache?.cell(column, row);
      if (found === undefined) {
        loadingCells.current++;
        return { kind: GridCellKind.Loading, allowOverlay: false };
      }
      // 試作: 色の出し方を確かめるための仮の色
      let bgCell: string | undefined;
      if (row % 25 === 0) bgCell = dark ? "#2d4766" : "#cfe3ff"; // 行の色（試験パターンのつもり）
      if (column === 5 && row >= 100 && row < 200) bgCell = dark ? "#3a3a3a" : "#e4e4e4"; // そのファイルにない列
      else if (found.changed && column >= FIXED_COLUMNS) bgCell = dark ? "#5a4a1a" : "#fff2a8"; // 変化したセル
      return {
        kind: GridCellKind.Text,
        data: found.text,
        displayData: found.text,
        allowOverlay: false,
        contentAlign: opened?.numeric[column] ? "right" : "left",
        themeOverride: bgCell ? { bgCell } : undefined,
      };
    },
    [cache, dark, opened],
  );

  // 見出しは 2 段（列名と日本語名）
  const drawHeader = useCallback<DrawHeaderCallback>(
    (args) => {
      const { ctx, rect, theme, columnIndex, isSelected, hoverAmount } = args;
      ctx.fillStyle = isSelected ? theme.accentColor : hoverAmount > 0 ? theme.bgHeaderHovered : theme.bgHeader;
      ctx.fillRect(rect.x, rect.y, rect.width, rect.height);
      ctx.save();
      ctx.beginPath();
      ctx.rect(rect.x + 4, rect.y, rect.width - 8, rect.height);
      ctx.clip();
      ctx.textBaseline = "middle";
      ctx.fillStyle = isSelected ? theme.accentFg : theme.textHeader;
      ctx.font = `600 13px ${theme.fontFamily}`;
      ctx.fillText(opened?.columns[columnIndex] ?? "", rect.x + 6, rect.y + rect.height * 0.32);
      ctx.fillStyle = isSelected ? theme.accentFg : theme.textMedium;
      ctx.font = `12px ${theme.fontFamily}`;
      ctx.fillText(opened?.japanese[columnIndex] ?? "", rect.x + 6, rect.y + rect.height * 0.72);
      ctx.restore();
    },
    [opened],
  );

  // 開いたら、見えているセルが全部届くまでの時間を測る
  useEffect(() => {
    if (opened === null) return;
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
        const total = performance.now() - loadStarted.current;
        const text =
          `${opened.path}  ${opened.rowCount.toLocaleString()} 行 × ${opened.columns.length} 列  ${opened.encoding}` +
          `  表示まで ${total.toFixed(0)} ms（読み込み ${opened.loadMs.toFixed(0)} ms、変化 ${opened.changeMs.toFixed(0)} ms）`;
        setStatus(text);
        log(`open: ${text}`);
        if (bench.current) void runBench();
        if (peek.current) {
          // 確認用: 横にスクロールし、灰色のセル（行 100〜）が見える所へ
          const scroller = document.querySelector<HTMLElement>(".dvn-scroller");
          if (scroller) {
            scroller.scrollLeft = 2500;
            scroller.scrollTop = 95 * 24;
          }
        }
      });
    };
    requestAnimationFrame(check);
  }, [opened]);

  // 計測モード: 縦・横に速くスクロールして、1 コマの時間と、読み込み中のセルが見えたコマの数を測る
  const runBench = useCallback(async () => {
    const scroller = document.querySelector<HTMLElement>(".dvn-scroller");
    if (scroller === null) {
      log("bench: スクロールの要素が見つかりません");
      return;
    }
    const measure = (label: string, step: (frame: number) => void, count: number) =>
      new Promise<void>((resolve) => {
        const times: number[] = [];
        let loadingFrames = 0;
        let last = performance.now();
        let frame = 0;
        const tick = () => {
          const now = performance.now();
          if (frame > 0) times.push(now - last);
          last = now;
          if (frame > 0 && loadingCells.current > 0) loadingFrames++;
          loadingCells.current = 0;
          if (frame >= count) {
            times.sort((a, b) => a - b);
            const avg = times.reduce((a, b) => a + b, 0) / times.length;
            const p95 = times[Math.floor(times.length * 0.95)];
            log(
              `bench ${label}: 平均 ${avg.toFixed(1)} ms/コマ, 95% ${p95.toFixed(1)} ms, 最大 ${times[times.length - 1].toFixed(1)} ms, ` +
                `読み込み中が見えたコマ ${loadingFrames}/${count}`,
            );
            resolve();
            return;
          }
          step(frame++);
          requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
      });
    await measure("縦に速く（1 コマ 900px）", () => (scroller.scrollTop += 900), 300);
    scroller.scrollTop = 0;
    await measure("縦にゆっくり（1 コマ 60px）", () => (scroller.scrollTop += 60), 300);
    await measure("横に速く（1 コマ 600px）", () => (scroller.scrollLeft += 600), 200);
    await measure("ページ送り（1 コマ 1 画面）", () => (scroller.scrollTop += scroller.clientHeight), 200);
    // コピー: 先頭の 3 行 × 5 列を選んでコピーする（結果はクリップボードを見て確かめる）
    scroller.scrollTop = 0;
    scroller.scrollLeft = 0;
    const chosen: GridSelection = {
      current: { cell: [0, 0], range: { x: 0, y: 0, width: 5, height: 3 }, rangeStack: [] },
      columns: CompactSelection.empty(),
      rows: CompactSelection.empty(),
    };
    selectionRef.current = chosen;
    setSelection(chosen);
    await new Promise((r) => setTimeout(r, 300));
    // クリップボードへの書き込みは、窓に入力の焦点があるときだけできる（実際に Ctrl+C するときと同じ）
    for (let i = 0; i < 100 && !document.hasFocus(); i++) await new Promise((r) => setTimeout(r, 100));
    gridRef.current?.focus();
    log(`bench copy: 選択 ${JSON.stringify(selectionRef.current.current?.range)}`);
    await copySelection();
    await new Promise((r) => setTimeout(r, 500));
    await new Promise((r) => setTimeout(r, 1500));
    log(`bench copy: 済み（窓に入力の焦点: ${document.hasFocus()}）`);
    void invoke("quit");
  }, []);

  return (
    <div className="app">
      <div className="toolbar">
        <button onClick={() => void chooseFile()}>開く…</button>
        <span>Rust 版の試作（Glide Data Grid）</span>
      </div>
      <div className="grid">
        {opened ? (
          <DataEditor
            ref={gridRef}
            columns={columns}
            rows={opened.rowCount}
            getCellContent={getCellContent}
            onVisibleRegionChanged={(range) => cache?.prefetch(range)}
            freezeColumns={FIXED_COLUMNS}
            rowMarkers="number"
            headerHeight={44}
            rowHeight={24}
            drawHeader={drawHeader}
            theme={dark ? DARK : LIGHT}
            smoothScrollX
            smoothScrollY
            keybindings={{ copy: false }}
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
            onColumnResize={(_column, width, index) => setWidths((w) => ({ ...w, [index]: width }))}
            width="100%"
            height="100%"
          />
        ) : (
          <div className="placeholder">「開く…」で CSV を選んでください。</div>
        )}
      </div>
      <div className="status">{status}</div>
    </div>
  );
}
