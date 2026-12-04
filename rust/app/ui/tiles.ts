// 表のセルを、行と列のブロック（タイル）ごとに Rust から取ってきて覚えておく。

export const TILE_ROWS = 128;
export const TILE_COLUMNS = 64;

/** Rust の get_tile が返すもの。 */
export interface Tile {
  /** 行×列の順のセルの文字列 */
  cells: string[];
  /** 列ごとの「数値の列か」 */
  numeric: boolean[];
  /** 行ごとの行番号の欄の文字 */
  rowLabels: string[];
  /** 行ごとの [背景色, 文字色]（色がなければ null） */
  rowColors: ([string, string] | null)[];
}

export interface Region {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface CellInfo {
  text: string;
  numeric: boolean;
  color: [string, string] | null;
}

/** タイルを取ってくる関数（行, 行数, 列, 列数）。 */
export type FetchTile = (row: number, rows: number, column: number, columns: number) => Promise<Tile>;

export class TileCache {
  private tiles = new Map<number, Tile>();
  private pending = new Set<number>();
  private disposed = false;

  constructor(
    private readonly rowCount: number,
    private readonly columnCount: number,
    private readonly fetchTile: FetchTile,
    /** タイルが届いたら、その範囲を描き直してもらう。 */
    private readonly onLoaded: (region: Region) => void,
  ) {}

  private key(rowBlock: number, columnBlock: number): number {
    return rowBlock * 65536 + columnBlock;
  }

  /** セルの中身。まだ届いていなければ undefined（取りに行く）。 */
  cell(column: number, row: number): CellInfo | undefined {
    const rowBlock = Math.floor(row / TILE_ROWS);
    const columnBlock = Math.floor(column / TILE_COLUMNS);
    const tile = this.tiles.get(this.key(rowBlock, columnBlock));
    if (tile === undefined) {
      this.request(rowBlock, columnBlock);
      return undefined;
    }
    const width = tile.numeric.length;
    const r = row - rowBlock * TILE_ROWS;
    const c = column - columnBlock * TILE_COLUMNS;
    return { text: tile.cells[r * width + c], numeric: tile.numeric[c], color: tile.rowColors[r] };
  }

  /** 見えている範囲と、その周り 1 タイル分を先に取っておく。 */
  prefetch(region: Region): void {
    if (this.rowCount === 0 || this.columnCount === 0) return;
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
      for (let c = firstColumn; c <= lastColumn; c++) this.request(r, c);
    }
  }

  /** 表を閉じたら呼ぶ（届いたタイルを捨てる）。 */
  dispose(): void {
    this.disposed = true;
    this.tiles.clear();
  }

  private request(rowBlock: number, columnBlock: number): void {
    const key = this.key(rowBlock, columnBlock);
    if (this.disposed || this.tiles.has(key) || this.pending.has(key)) return;
    this.pending.add(key);
    const row = rowBlock * TILE_ROWS;
    const column = columnBlock * TILE_COLUMNS;
    this.fetchTile(row, TILE_ROWS, column, TILE_COLUMNS).then(
      (tile) => {
        this.pending.delete(key);
        if (this.disposed) return;
        this.tiles.set(key, tile);
        this.onLoaded({
          x: column,
          y: row,
          width: Math.min(TILE_COLUMNS, this.columnCount - column),
          height: Math.min(TILE_ROWS, this.rowCount - row),
        });
      },
      () => this.pending.delete(key), // 取れなければ、次に見えたときにもう一度取りに行く
    );
  }
}
