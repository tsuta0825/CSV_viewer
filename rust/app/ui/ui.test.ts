import { describe, expect, it } from "vitest";

import { actionOf, type KeyLike, menuKeyOf } from "./keys";
import { estimateWidth, formatCount, headerHeight, rowHeight, scaleWidths, statusText } from "./layout";
import { TILE_COLUMNS, TILE_ROWS, type Tile, TileCache } from "./tiles";

const key = (k: string, code: string, extra: Partial<KeyLike> = {}): KeyLike => ({
  key: k,
  code,
  ctrlKey: true,
  shiftKey: false,
  altKey: false,
  metaKey: false,
  ...extra,
});

describe("ショートカット", () => {
  it("文字の大きさは日本語キーボードの組み合わせでも変えられる", () => {
    expect(actionOf(key("+", "Semicolon", { shiftKey: true }))).toBe("zoomIn"); // Ctrl+Shift+;（Ctrl++）
    expect(actionOf(key(";", "Semicolon"))).toBe("zoomIn");
    expect(actionOf(key("=", "Equal"))).toBe("zoomIn"); // 英語キーボードの Ctrl+=
    expect(actionOf(key("+", "NumpadAdd"))).toBe("zoomIn");
    expect(actionOf(key("-", "Minus"))).toBe("zoomOut");
    expect(actionOf(key("=", "Minus", { shiftKey: true }))).toBe("zoomOut"); // 日本語キーボードの Ctrl+Shift+-
    expect(actionOf(key("-", "NumpadSubtract"))).toBe("zoomOut");
  });

  it("Ctrl+O・Ctrl+Q。Ctrl なしや Shift つきは違う", () => {
    expect(actionOf(key("o", "KeyO"))).toBe("open");
    expect(actionOf(key("Q", "KeyQ"))).toBe("quit");
    expect(actionOf(key("o", "KeyO", { ctrlKey: false }))).toBeNull();
    expect(actionOf(key("O", "KeyO", { shiftKey: true }))).toBeNull();
    expect(actionOf(key("o", "KeyO", { altKey: true }))).toBeNull();
  });
});

describe("画面の決まり", () => {
  it("列幅は見出しと先頭の行から決め、40〜300 px に収める", () => {
    const measure = (text: string) => text.length * 10;
    expect(estimateWidth(measure, ["日本語名", "name"], "")).toBe(68);
    expect(estimateWidth(measure, ["a"], "1234567890")).toBe(114);
    expect(estimateWidth(measure, [""], "")).toBe(40);
    expect(estimateWidth(measure, ["x"], "y".repeat(100))).toBe(300);
  });

  it("文字サイズの比で列幅を伸び縮みさせる", () => {
    expect(scaleWidths([100, 41], 0.5)).toEqual([50, 40]);
  });

  it("行と見出しの高さ（9 pt で Python 版と同じ 24 px）", () => {
    expect(rowHeight(12)).toBe(24);
    expect(headerHeight(12, true)).toBe(40);
    expect(headerHeight(12, false)).toBe(24);
  });

  it("ステータスの文", () => {
    expect(formatCount(1234567)).toBe("1,234,567");
    expect(formatCount(12)).toBe("12");
    expect(
      statusText({ fileName: "OC_1.csv", rowCount: 1200, columnCount: 800, encoding: "utf-8", delimiter: "カンマ" }),
    ).toBe("OC_1.csv   |   1,200 行   |   800 列   |   utf-8   |   区切り: カンマ");
  });
});

describe("タイル", () => {
  const rowCount = TILE_ROWS * 2 + 5;
  const columnCount = TILE_COLUMNS + 3;
  const fetched: string[] = [];
  const fetchTile = (row: number, rows: number, column: number, columns: number): Promise<Tile> => {
    fetched.push(`${row}:${column}`);
    const height = Math.min(rows, rowCount - row);
    const width = Math.min(columns, columnCount - column);
    const cells: string[] = [];
    for (let r = 0; r < height; r++) for (let c = 0; c < width; c++) cells.push(`${row + r},${column + c}`);
    return Promise.resolve({
      cells,
      numeric: Array.from({ length: width }, (_, c) => (column + c) % 2 === 0),
      rowLabels: Array.from({ length: height }, (_, r) => String(row + r + 1)),
      rowColors: Array.from({ length: height }, (_, r) => ((row + r) % 3 === 0 ? ["#ffd54f", "#000000"] : null)),
    });
  };

  it("届いたタイルから、端のタイルでも正しいセルを返す", async () => {
    const loaded: number[] = [];
    const cache = new TileCache(rowCount, columnCount, fetchTile, (region) => loaded.push(region.width));
    expect(cache.cell(TILE_COLUMNS + 2, TILE_ROWS * 2 + 4)).toBeUndefined();
    expect(cache.cell(TILE_COLUMNS + 1, TILE_ROWS * 2 + 3)).toBeUndefined(); // 同じタイルは 2 度取らない
    await Promise.resolve();
    expect(fetched).toEqual([`${TILE_ROWS * 2}:${TILE_COLUMNS}`]);
    expect(loaded).toEqual([3]);
    expect(cache.cell(TILE_COLUMNS + 2, TILE_ROWS * 2 + 4)).toEqual({
      text: `${TILE_ROWS * 2 + 4},${TILE_COLUMNS + 2}`,
      numeric: true,
      color: null,
    });
    expect(cache.cell(TILE_COLUMNS + 1, TILE_ROWS * 2 + 2)?.color).toEqual(["#ffd54f", "#000000"]);
  });

  it("見えている範囲の周りも先に取る", () => {
    fetched.length = 0;
    const cache = new TileCache(rowCount, columnCount, fetchTile, () => {});
    cache.prefetch({ x: 0, y: 0, width: 10, height: 30 });
    expect(fetched.sort()).toEqual(["0:0", `0:${TILE_COLUMNS}`, `${TILE_ROWS}:0`, `${TILE_ROWS}:${TILE_COLUMNS}`].sort());
  });
});

describe("メニューの頭文字", () => {
  it("Alt＋F・Alt＋V でメニューを開く", () => {
    const alt = (code: string, extra: Partial<KeyLike> = {}) =>
      menuKeyOf({ key: "x", code, ctrlKey: false, shiftKey: false, altKey: true, metaKey: false, ...extra });
    expect(alt("KeyF")).toBe("f");
    expect(alt("KeyV")).toBe("v");
    expect(alt("KeyX")).toBeNull();
    expect(alt("KeyF", { ctrlKey: true })).toBeNull();
    expect(alt("KeyF", { altKey: false })).toBeNull();
  });
});
