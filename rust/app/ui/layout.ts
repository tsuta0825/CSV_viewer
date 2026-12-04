// 文字サイズ・行の高さ・列幅・ステータスの文など、画面の決まり（Python 版と同じ値）。

/** Windows の標準の文字サイズ（pt）。設定が 0 のときに使う。 */
export const DEFAULT_FONT_SIZE = 9;
export const FONT_FAMILY = '"Yu Gothic UI", "Meiryo UI", sans-serif';

export const MAX_AUTO_COLUMN_WIDTH = 300;
export const MIN_COLUMN_WIDTH = 40;
const CELL_EXTRA_WIDTH = 14; // セルの左右の余白
const HEADER_EXTRA_WIDTH = 28; // 見出しの左右の余白
const ROW_EXTRA_HEIGHT = 8; // 行の高さ = 文字の高さ + これ

/** pt を画面の px にする（96 dpi で 1 pt = 4/3 px）。 */
export function fontPx(points: number): number {
  return Math.round((points * 4) / 3);
}

/** 文字の高さ（px）。Yu Gothic UI は文字サイズの 1.34 倍ほど。 */
export function lineHeight(px: number): number {
  return Math.round(px * 1.34);
}

export function rowHeight(px: number): number {
  return lineHeight(px) + ROW_EXTRA_HEIGHT;
}

/** 列見出しの高さ。日本語名があれば 2 段。 */
export function headerHeight(px: number, twoLines: boolean): number {
  return lineHeight(px) * (twoLines ? 2 : 1) + ROW_EXTRA_HEIGHT;
}

export function clampFontSize(size: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, Math.round(size)));
}

/**
 * 列見出しと先頭の行の文字幅から列幅を決める（Python 版の _estimate_width）。
 * measure は文字列の幅（px）を返す関数。
 */
export function estimateWidth(measure: (text: string) => number, headerLines: string[], sample: string): number {
  let width = Math.max(0, ...headerLines.map(measure)) + HEADER_EXTRA_WIDTH;
  if (sample) width = Math.max(width, measure(sample) + CELL_EXTRA_WIDTH);
  return Math.round(Math.max(MIN_COLUMN_WIDTH, Math.min(MAX_AUTO_COLUMN_WIDTH, width)));
}

/** 文字サイズを変えたとき、列幅を文字サイズの比で伸び縮みさせる。 */
export function scaleWidths(widths: number[], ratio: number): number[] {
  return widths.map((w) => Math.max(MIN_COLUMN_WIDTH, Math.round(w * ratio)));
}

/** Python の f"{n:,}" と同じ（3 桁ごとのカンマ）。 */
export function formatCount(n: number): string {
  return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

export interface StatusSource {
  fileName: string;
  rowCount: number;
  columnCount: number;
  encoding: string;
  delimiter: string;
}

/** ステータスバーの文（Python 版の _update_status）。 */
export function statusText(s: StatusSource): string {
  return [
    s.fileName,
    `${formatCount(s.rowCount)} 行`,
    `${formatCount(s.columnCount)} 列`,
    s.encoding,
    `区切り: ${s.delimiter}`,
  ].join("   |   ");
}
