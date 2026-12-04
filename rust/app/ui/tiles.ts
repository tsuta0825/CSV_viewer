// 表のセルを、行と列のブロック（タイル）ごとに Rust から取ってきて覚えておく。
import { invoke } from "@tauri-apps/api/core";

export const TILE_ROWS = 128;
export const TILE_COLUMNS = 64;

export interface Tile {
  cells: string[];
  changed: number[];
}

interface Region {
  x: number;
  y: number;
  width: number;
  height: number;
}

export class TileCache {
  private tiles = new Map<string, Tile>();
  private pending = new Set<string>();

  constructor(
    private readonly id: number,
    private readonly rowCount: number,
    private readonly columnCount: number,
    /** タイルが届いたら、その範囲（列, 行, 幅, 高さ）を描き直してもらう。 */
    private readonly onLoaded: (region: Region) => void,
  ) {}

  private key(rowBlock: number, columnBlock: number): string {
    return `${rowBlock}:${columnBlock}`;
  }

  /** セルの中身。まだ届いていなければ undefined（取りに行く）。 */
  cell(column: number, row: number): { text: string; changed: boolean } | undefined {
    const rowBlock = Math.floor(row / TILE_ROWS);
    const columnBlock = Math.floor(column / TILE_COLUMNS);
    const tile = this.tiles.get(this.key(rowBlock, columnBlock));
    if (tile === undefined) {
      this.request(rowBlock, columnBlock);
      return undefined;
    }
    const width = Math.min(TILE_COLUMNS, this.columnCount - columnBlock * TILE_COLUMNS);
    const index = (row - rowBlock * TILE_ROWS) * width + (column - columnBlock * TILE_COLUMNS);
    return { text: tile.cells[index], changed: tile.changed[index] === 1 };
  }

  /** 見えている範囲と、その周り 1 タイル分を先に取っておく。 */
  prefetch(region: Region): void {
    const firstRow = Math.max(0, Math.floor(region.y / TILE_ROWS) - 1);
    const lastRow = Math.min(
      Math.floor((this.rowCount - 1) / TILE_ROWS),
      Math.floor((region.y + region.height) / TILE_ROWS) + 1,
    );
    const firstColumn = Math.max(0, Math.floor(region.x / TILE_COLUMNS) - 1);
    const lastColumn = Math.min(
      Math.floor((this.columnCount - 1) / TILE_COLUMNS),
      Math.floor((region.x + region.width) / TILE_COLUMNS) + 1,
    );
    for (let r = firstRow; r <= lastRow; r++) {
      for (let c = firstColumn; c <= lastColumn; c++) {
        this.request(r, c);
      }
    }
  }

  private request(rowBlock: number, columnBlock: number): void {
    const key = this.key(rowBlock, columnBlock);
    if (this.tiles.has(key) || this.pending.has(key)) return;
    this.pending.add(key);
    const row = rowBlock * TILE_ROWS;
    const column = columnBlock * TILE_COLUMNS;
    void invoke<Tile>("get_tile", {
      id: this.id,
      row,
      rows: TILE_ROWS,
      column,
      columns: TILE_COLUMNS,
    }).then((tile) => {
      this.pending.delete(key);
      this.tiles.set(key, tile);
      this.onLoaded({
        x: column,
        y: row,
        width: Math.min(TILE_COLUMNS, this.columnCount - column),
        height: Math.min(TILE_ROWS, this.rowCount - row),
      });
    });
  }
}
