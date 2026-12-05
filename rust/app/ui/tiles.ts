// 表のセルを、行と列のブロック（タイル）ごとに Rust から取ってきて覚えておく。

export const TILE_ROWS = 128;
export const TILE_COLUMNS = 64;

/** Rust の get_tile が返すもの。 */
export interface Tile {
  /** 行×列の順のセルの文字列 */
  cells: string[];
  /** 行×列の順のセルの印（FLAG_ABSENT・FLAG_CHANGED） */
  flags: number[];
  /** 列ごとの「数値の列か」 */
  numeric: boolean[];
  /** 行ごとの行番号の欄の文字 */
  rowLabels: string[];
  /** 行ごとの [背景色, 文字色]（色がなければ null） */
  rowColors: ([string, string] | null)[];
  /** 行ごとの「補助 CSV の行か」 */
  auxRows: boolean[];
  /** 行ごとの行番号の欄のツールチップ（補助の行だけ） */
  rowTooltips: (string | null)[];
}

/** その行にもともとない列のセル */
export const FLAG_ABSENT = 1;
/** 上の行から変化したセル */
export const FLAG_CHANGED = 2;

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
  absent: boolean;
  changed: boolean;
  aux: boolean;
}

export interface RowInfo {
  label: string;
  tooltip: string | null;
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
    /** 同じ表の前の版（届くまではこちらの中身を出して、ちらつかせない） */
    private previous: TileCache | null = null,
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
      return this.previous?.loadedCell(column, row);
    }
    const width = tile.numeric.length;
    const r = row - rowBlock * TILE_ROWS;
    const c = column - columnBlock * TILE_COLUMNS;
    const flags = tile.flags[r * width + c];
    return {
      text: tile.cells[r * width + c],
      numeric: tile.numeric[c],
      color: tile.rowColors[r],
      absent: (flags & FLAG_ABSENT) !== 0,
      changed: (flags & FLAG_CHANGED) !== 0,
      aux: tile.auxRows[r],
    };
  }

  /** 届いているセルだけ（取りに行かない）。 */
  private loadedCell(column: number, row: number): CellInfo | undefined {
    if (row >= this.rowCount || column >= this.columnCount) return undefined;
    const tile = this.tiles.get(this.key(Math.floor(row / TILE_ROWS), Math.floor(column / TILE_COLUMNS)));
    return tile === undefined ? undefined : this.cell(column, row);
  }

  /** 行番号の欄。まだ届いていなければ undefined（取りに行く）。 */
  row(row: number): RowInfo | undefined {
    const rowBlock = Math.floor(row / TILE_ROWS);
    const tile = this.tiles.get(this.key(rowBlock, 0));
    if (tile === undefined) {
      this.request(rowBlock, 0);
      return undefined;
    }
    const r = row - rowBlock * TILE_ROWS;
    return { label: tile.rowLabels[r], tooltip: tile.rowTooltips[r] };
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

  /** 表を替えたら呼ぶ（もう取りに行かない。届いた分は、次の版が届くまでの代わりに使うことがある）。 */
  /** 取りに行っているタイルがあるか、まだ前の版の中身を出している */
  /** 届いたタイルの数（計測で「まだ 1 枚も描いていない」を見分ける） */
  get loadedTiles(): number {
    return this.tiles.size;
  }

  get busy(): boolean {
    return this.pending.size > 0 || this.previous !== null;
  }

  dispose(): void {
    this.disposed = true;
    this.previous = null;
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
        if (this.pending.size === 0) this.previous = null; // 見えている辺りが届いたら前の版は要らない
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
