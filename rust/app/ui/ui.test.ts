import { describe, expect, it } from "vitest";

import { BASIC_COLORS, normalizeColor } from "./dialogs";
import {
  addHiddenColumn,
  autoDetect,
  auxColumnList,
  auxFileNote,
  columnLabel,
  conflictText,
  describeFilePattern,
  describeRule,
  matchesSearch,
  moveItem,
  newRule,
  nextNumberedName,
  showColumnName,
  startPath,
  toggleColor,
} from "./editing";
import { commandOf, commandOfMenu, type KeyLike, menuKeyOf } from "./keys";
import { estimateWidth, formatCount, headerHeight, needsTooltip, rowHeight, scaleWidths, textColorFor } from "./layout";
import { FLAG_ABSENT, FLAG_CHANGED, TILE_COLUMNS, TILE_ROWS, type Tile, TileCache } from "./tiles";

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
    expect(commandOf(key("+", "Semicolon", { shiftKey: true }))).toBe("zoomIn"); // Ctrl+Shift+;（Ctrl++）
    expect(commandOf(key(";", "Semicolon"))).toBe("zoomIn");
    expect(commandOf(key("=", "Equal"))).toBe("zoomIn"); // 英語キーボードの Ctrl+=
    expect(commandOf(key("+", "NumpadAdd"))).toBe("zoomIn");
    expect(commandOf(key("-", "Minus"))).toBe("zoomOut");
    expect(commandOf(key("=", "Minus", { shiftKey: true }))).toBe("zoomOut"); // 日本語キーボードの Ctrl+Shift+-
    expect(commandOf(key("-", "NumpadSubtract"))).toBe("zoomOut");
  });

  it("Python 版と同じキー", () => {
    expect(commandOf(key("o", "KeyO"))).toBe("open");
    expect(commandOf(key("Q", "KeyQ"))).toBe("quit");
    expect(commandOf(key("F5", "F5", { ctrlKey: false }))).toBe("reload");
    expect(commandOf(key("F1", "F1", { ctrlKey: false }))).toBe("shortcuts");
    expect(commandOf(key("f", "KeyF"))).toBe("focusFilter");
    expect(commandOf(key("d", "KeyD"))).toBe("changeFilter");
    expect(commandOf(key("D", "KeyD", { shiftKey: true }))).toBe("changeHighlight");
    expect(commandOf(key("r", "KeyR"))).toBe("aux");
    expect(commandOf(key("A", "KeyA", { shiftKey: true }))).toBe("combined");
    expect(commandOf(key("g", "KeyG"))).toBe("focusJump");
    expect(commandOf(key("e", "KeyE"))).toBe("onlyPriority");
    expect(commandOf(key("Tab", "Tab"))).toBe("nextTab");
    expect(commandOf(key("Tab", "Tab", { shiftKey: true }))).toBe("prevTab");
    expect(commandOf(key("PageDown", "PageDown"))).toBe("nextTab");
    expect(commandOf(key("PageUp", "PageUp"))).toBe("prevTab");
    expect(commandOf(key("1", "Digit1"))).toBe("set:0");
    expect(commandOf(key("9", "Digit9"))).toBe("set:8");
    expect(commandOf(key("0", "Digit0"))).toBe("setNone");
    expect(commandOf(key(",", "Comma"))).toBe("settings");
  });

  it("Ctrl なしや Alt つき、Shift つきの違うキーは何もしない", () => {
    expect(commandOf(key("o", "KeyO", { ctrlKey: false }))).toBeNull();
    expect(commandOf(key("O", "KeyO", { shiftKey: true }))).toBeNull();
    expect(commandOf(key("o", "KeyO", { altKey: true }))).toBeNull();
    expect(commandOf(key("F5", "F5", { ctrlKey: false, shiftKey: true }))).toBeNull();
    expect(commandOf(key("a", "KeyA"))).toBeNull(); // Ctrl+A は表の「すべて選択」
    expect(commandOf(key("c", "KeyC"))).toBeNull(); // Ctrl+C は表のコピー
  });

  it("メニューの項目", () => {
    expect(commandOfMenu("change_filter")).toBe("changeFilter");
    expect(commandOfMenu("set_3")).toBe("set:3");
    expect(commandOfMenu("set_none")).toBe("setNone");
    expect(commandOfMenu("theme_dark")).toBeNull();
    expect(commandOfMenu("settings")).toBe("settings");
    expect(commandOfMenu("edit_columns")).toBe("editColumns");
    expect(commandOfMenu("manage_sets")).toBe("manageSets");
    expect(commandOfMenu("edit_exclude")).toBe("editExclude");
    expect(commandOfMenu("color_rules")).toBe("colorRules");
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

  it("数の書き方（3 桁ごとのカンマ）", () => {
    expect(formatCount(1234567)).toBe("1,234,567");
    expect(formatCount(12)).toBe("12");
  });

  it("背景色の上の文字色は Rust と同じ決まり", () => {
    expect(textColorFor("#d9d9d9")).toBe("#000000");
    expect(textColorFor("#3c3c3c")).toBe("#ffffff");
    expect(textColorFor("#fff6d5")).toBe("#000000");
    expect(textColorFor("#4a4226")).toBe("#ffffff");
    expect(textColorFor("#ff0000")).toBe("#ffffff");
    expect(textColorFor("bad")).toBe("#000000");
  });

  it("長いか改行のあるセルだけツールチップを出す（40 文字から）", () => {
    expect(needsTooltip("あ".repeat(39))).toBe(false);
    expect(needsTooltip("あ".repeat(40))).toBe(true);
    expect(needsTooltip("a\nb")).toBe(true);
  });
});

describe("色を選ぶ", () => {
  it("#rrggbb に直す", () => {
    expect(normalizeColor(" FFD54F ")).toBe("#ffd54f");
    expect(normalizeColor("#12ab3C")).toBe("#12ab3c");
    expect(normalizeColor("#12345")).toBeNull();
    expect(normalizeColor("red")).toBeNull();
  });

  it("基本の色は Qt と同じ 48 色", () => {
    expect(BASIC_COLORS).toHaveLength(48);
    expect(BASIC_COLORS.every((c) => normalizeColor(c) === c)).toBe(true);
  });
});

describe("タイル", () => {
  const rowCount = TILE_ROWS * 2 + 5;
  const columnCount = TILE_COLUMNS + 3;
  const fetched: string[] = [];
  const makeFetch =
    (prefix: string) =>
    (row: number, rows: number, column: number, columns: number): Promise<Tile> => {
      fetched.push(`${row}:${column}`);
      const height = Math.min(rows, rowCount - row);
      const width = Math.min(columns, columnCount - column);
      const cells: string[] = [];
      const flags: number[] = [];
      for (let r = 0; r < height; r++) {
        for (let c = 0; c < width; c++) {
          cells.push(`${prefix}${row + r},${column + c}`);
          flags.push((column + c) % 5 === 0 ? FLAG_CHANGED : (row + r) % 7 === 0 ? FLAG_ABSENT : 0);
        }
      }
      return Promise.resolve({
        cells,
        flags,
        numeric: Array.from({ length: width }, (_, c) => (column + c) % 2 === 0),
        rowLabels: Array.from({ length: height }, (_, r) => String(row + r + 1)),
        rowColors: Array.from({ length: height }, (_, r) => ((row + r) % 3 === 0 ? ["#ffd54f", "#000000"] : null)),
        auxRows: Array.from({ length: height }, (_, r) => (row + r) % 4 === 1),
        rowTooltips: Array.from({ length: height }, (_, r) => ((row + r) % 4 === 1 ? "補助" : null)),
      });
    };
  const fetchTile = makeFetch("");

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
      absent: false,
      changed: false,
      aux: false,
    });
    expect(cache.cell(TILE_COLUMNS + 1, TILE_ROWS * 2 + 2)?.color).toEqual(["#ffd54f", "#000000"]);
  });

  it("セルの印と行番号の欄", async () => {
    const cache = new TileCache(rowCount, columnCount, fetchTile, () => {});
    cache.cell(0, 0);
    await Promise.resolve();
    expect(cache.cell(5, 1)?.changed).toBe(true);
    expect(cache.cell(1, 7)?.absent).toBe(true);
    expect(cache.cell(1, 1)?.aux).toBe(true);
    expect(cache.row(1)).toEqual({ label: "2", tooltip: "補助" });
    expect(cache.row(2)).toEqual({ label: "3", tooltip: null });
  });

  it("見えている範囲の周りも先に取る", () => {
    fetched.length = 0;
    const cache = new TileCache(rowCount, columnCount, fetchTile, () => {});
    cache.prefetch({ x: 0, y: 0, width: 10, height: 30 });
    expect(fetched.sort()).toEqual(["0:0", `0:${TILE_COLUMNS}`, `${TILE_ROWS}:0`, `${TILE_ROWS}:${TILE_COLUMNS}`].sort());
  });

  it("同じ表の新しい版は、届くまで前の版の中身を出す", async () => {
    const old = new TileCache(rowCount, columnCount, fetchTile, () => {});
    old.cell(0, 0);
    await Promise.resolve();
    old.dispose();
    const next = new TileCache(rowCount, columnCount, makeFetch("新"), () => {}, old);
    expect(next.cell(0, 0)?.text).toBe("0,0"); // 前の版
    expect(next.cell(0, TILE_ROWS)).toBeUndefined(); // 前の版にもない
    await Promise.resolve();
    expect(next.cell(0, 0)?.text).toBe("新0,0");
  });
});

describe("メニューの頭文字", () => {
  it("Alt＋頭文字でメニューを開く", () => {
    const alt = (code: string, extra: Partial<KeyLike> = {}) =>
      menuKeyOf({ key: "x", code, ctrlKey: false, shiftKey: false, altKey: true, metaKey: false, ...extra });
    expect(["KeyF", "KeyV", "KeyC", "KeyR", "KeyS", "KeyH"].map((c) => alt(c))).toEqual(["f", "v", "c", "r", "s", "h"]);
    expect(alt("KeyX")).toBeNull();
    expect(alt("KeyF", { ctrlKey: true })).toBeNull();
    expect(alt("KeyF", { altKey: false })).toBeNull();
  });
});

describe("ダイアログの決まり", () => {
  const japanese = { score: "得点" };
  const operators = [
    { op: "equals", label: "と等しい", values: 1 },
    { op: "empty", label: "が空欄", values: 0 },
    { op: "between", label: "以上〜以下（数値）", values: 2 },
  ];

  it("列名は「列名（日本語名）」で、日本語名でも探せる", () => {
    expect(columnLabel("score", japanese)).toBe("score（得点）");
    expect(columnLabel("id", japanese)).toBe("id");
    expect(matchesSearch("得", "score", japanese)).toBe(true);
    expect(matchesSearch(" SCO ", "score", japanese)).toBe(true);
    expect(matchesSearch("x", "score", japanese)).toBe(false);
    expect(showColumnName(" a")).toBe('" a"');
    expect(showColumnName("a")).toBe("a");
  });

  it("並べ替えは端で止まる", () => {
    const items = ["a", "b", "c"];
    expect(moveItem(items, 0, 1)).toEqual(["b", "a", "c"]);
    expect(moveItem(items, 0, -1)).toBe(items);
    expect(moveItem(items, 2, 1)).toBe(items);
  });

  it("新しい除外リストの名前は、ない番号を探す", () => {
    expect(nextNumberedName([], "除外リスト")).toBe("除外リスト1");
    const sets = [
      { name: "除外リスト1", columns: [] },
      { name: "除外リスト3", columns: [] },
    ];
    expect(nextNumberedName(sets, "除外リスト")).toBe("除外リスト4");
    expect(nextNumberedName(sets.slice(0, 1), "除外リスト")).toBe("除外リスト2");
  });

  it("同じ名前があるときの文は 5 個まで並べる", () => {
    expect(conflictText("列セット", ["a"])).toBe("同じ名前の列セットが 1 個あります: 「a」");
    expect(conflictText("列セット", ["1", "2", "3", "4", "5", "6"])).toBe(
      "同じ名前の列セットが 6 個あります: 「1」、「2」、「3」、「4」、「5」 ほか",
    );
  });

  it("自動検出は基準以上の列を高い順にチェック付きで入れる", () => {
    const rates = [
      { name: "time", rate: 1 },
      { name: "count", rate: 0.9 },
      { name: "mode", rate: 0.2 },
      { name: "time", rate: 0 }, // 同じ名前は最初の列
      { name: "seq", rate: 0.95 },
    ];
    const result = autoDetect(rates, 90, [
      { name: "count", checked: false },
      { name: "memo", checked: true },
    ]);
    expect(result.added).toEqual(["time", "seq", "count"]);
    expect(result.excluded).toEqual([
      { name: "count", checked: true },
      { name: "memo", checked: true },
      { name: "time", checked: true },
      { name: "seq", checked: true },
    ]);
    expect(autoDetect(rates, 90, result.excluded).added).toEqual([]);
  });

  it("色のルールの説明は Python 版と同じ", () => {
    const rule = newRule([], ["id", "score"]);
    expect(rule).toEqual({
      name: "ルール1",
      color: "#ffd54f",
      conditions: [{ column: "id", op: "equals", value: "", value2: "" }],
      enabled: true,
      match_any: false,
    });
    expect(describeRule({ ...rule, conditions: [] }, operators)).toBe("（条件なし）");
    expect(
      describeRule(
        {
          ...rule,
          conditions: [
            { column: "a", op: "equals", value: "1", value2: "" },
            { column: "b", op: "empty", value: "", value2: "" },
            { column: "c", op: "between", value: "1", value2: "5" },
          ],
        },
        operators,
      ),
    ).toBe("a が 1 と等しい かつ b が空欄 かつ c が 1〜5");
    const any = {
      ...rule,
      match_any: true,
      conditions: [
        { column: "a", op: "equals", value: "1", value2: "" },
        { column: "b", op: "empty", value: "", value2: "" },
      ],
    };
    expect(describeRule(any, operators)).toBe("a が 1 と等しい または b が空欄");
  });

  it("ファイルを選ぶ最初の場所", () => {
    expect(startPath("C:/data", true, "列セット.json")).toBe(String.raw`C:/data\列セット.json`);
    expect(startPath("C:/data/", true)).toBe("C:/data/");
    expect(startPath("C:/gone", false, "列セット.json")).toBe("列セット.json");
    expect(startPath("", false)).toBeUndefined();
  });

  it("設定画面の説明", () => {
    expect(describeFilePattern(" OC_#.csv ")).toBe("OC_数字.csv");
    expect(auxFileNote("", null)).toBe("空欄のときは差し込みを使いません。");
    expect(auxFileNote("ev_#.csv", null)).toContain("ev_数字.csv を番号の順につなげて");
    expect(auxFileNote("ev.csv", null)).toBe("開いたフォルダの直下の ev.csv を使います（大文字小文字は区別しない）。");
    expect(auxFileNote("a?.csv", "使えない文字")).toBe("使えない文字");
  });

  it("補助 CSV の列の一覧と、表示しない列の追加", () => {
    const list = auxColumnList(["key", "a", "b"], ["b", "gone"]);
    expect(list).toEqual([
      { name: "key", shown: true, missing: false },
      { name: "a", shown: true, missing: false },
      { name: "b", shown: false, missing: false },
      { name: "gone", shown: false, missing: true },
    ]);
    expect(auxColumnList(null, ["x"])).toEqual([{ name: "x", shown: false, missing: false }]);
    expect(addHiddenColumn(list, "a")[1].shown).toBe(false);
    expect(addHiddenColumn(list, "new").at(-1)).toEqual({ name: "new", shown: false, missing: false });
    expect(addHiddenColumn(list, "  ")).toBe(list);
  });

  it("色の絞り込みの一覧で色を押す", () => {
    const none = [
      { color: "#ff0000", checked: false },
      { color: "", checked: false },
    ];
    expect(toggleColor(none, "")).toEqual([""]); // 絞り込んでいなければその色だけ
    const red = [
      { color: "#ff0000", checked: true },
      { color: "", checked: false },
    ];
    expect(toggleColor(red, "")).toEqual(["#ff0000", ""]);
    expect(toggleColor(red, "#ff0000")).toBeNull(); // 全部外したらやめる
  });
});
