// 設定を編集するダイアログ（列の並び・列セットの管理・除外リストの編集・色のルール）と、その部品。
// 中で変えたものは OK を押すまで画面が持ち、OK で onDone に渡す（Python 版と同じ）。
import { message, open, save } from "@tauri-apps/plugin-dialog";
import type React from "react";
import { type ReactNode, type RefObject, useEffect, useMemo, useRef, useState } from "react";

import {
  type ColorRule,
  type ColumnSet,
  type Condition,
  type DialogData,
  exportSets,
  importSets,
  isDir,
  mergeImportedSets,
  type RateRow,
  type SetsKind,
} from "./api";
import { ColorDialog, Dialog, TextPrompt } from "./dialogs";
import {
  autoDetect,
  baseName,
  columnLabel,
  conflictText,
  describeColumns,
  describeRule,
  type Excluded,
  findByName,
  formatRate,
  matchesSearch,
  moveItem,
  newCondition,
  newRule,
  nextNumberedName,
  parentFolder,
  startPath,
  unique,
  valueCount,
} from "./editing";
import { textColorFor } from "./layout";

const MAX_SHORTCUT_SETS = 9;

// ---- 部品 ----

export interface ListItem {
  key: string;
  text: ReactNode;
  /** 選べない（灰色） */
  disabled?: boolean;
  italic?: boolean;
  /** チェックの印（onCheck を渡したときだけ出す） */
  checked?: boolean;
  title?: string;
  /** 頭に出す色の四角 */
  color?: string;
}

/** 一覧（Qt の QListWidget に当たる）。選んでいるものは key で持つ。最後に選んだものが「今の行」。 */
export function ListBox(props: {
  items: ListItem[];
  selected: string[];
  onSelect: (keys: string[]) => void;
  multi?: boolean;
  onActivate?: (key: string) => void;
  onCheck?: (key: string, checked: boolean) => void;
  onKeyDown?: (event: React.KeyboardEvent) => void;
  className?: string;
  boxRef?: RefObject<HTMLDivElement>;
  disabled?: boolean;
  header?: ReactNode;
}) {
  const anchor = useRef<string | null>(null);
  const own = useRef<HTMLDivElement>(null);
  const box = props.boxRef ?? own;
  const current = props.selected[props.selected.length - 1];
  useEffect(() => {
    box.current?.querySelector(".list-item.current")?.scrollIntoView({ block: "nearest" });
  }, [current, box]);
  const enabled = props.items.filter((i) => !i.disabled).map((i) => i.key);

  const click = (item: ListItem, event: React.MouseEvent) => {
    if (item.disabled || props.disabled || event.button !== 0) return;
    if (props.multi && event.ctrlKey) {
      const has = props.selected.includes(item.key);
      props.onSelect(has ? props.selected.filter((k) => k !== item.key) : [...props.selected, item.key]);
      anchor.current = item.key;
    } else if (props.multi && event.shiftKey && anchor.current !== null && enabled.includes(anchor.current)) {
      const [a, b] = [enabled.indexOf(anchor.current), enabled.indexOf(item.key)];
      const range = enabled.slice(Math.min(a, b), Math.max(a, b) + 1);
      props.onSelect(a <= b ? range : range.reverse());
    } else {
      props.onSelect([item.key]);
      anchor.current = item.key;
    }
  };

  const keyDown = (event: React.KeyboardEvent) => {
    props.onKeyDown?.(event);
    if (event.defaultPrevented || props.disabled || enabled.length === 0) return;
    const index = current === undefined ? -1 : enabled.indexOf(current);
    let next = -2;
    if (event.key === "ArrowDown") next = Math.min(index + 1, enabled.length - 1);
    else if (event.key === "ArrowUp") next = Math.max(index - 1, 0);
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = enabled.length - 1;
    else if (event.key === " " && props.onCheck && current !== undefined) {
      event.preventDefault();
      const item = props.items.find((i) => i.key === current);
      if (item) props.onCheck(current, !item.checked);
      return;
    }
    if (next === -2) return;
    event.preventDefault();
    props.onSelect([enabled[next]]);
    anchor.current = enabled[next];
  };

  return (
    <div
      className={`list ${props.className ?? ""} ${props.disabled ? "disabled" : ""}`}
      tabIndex={0}
      ref={box}
      onKeyDown={keyDown}
    >
      {props.header}
      {props.items.map((item) => {
        const classes = ["list-item"];
        if (props.selected.includes(item.key)) classes.push("selected");
        if (item.key === current) classes.push("current");
        if (item.disabled) classes.push("disabled");
        if (item.italic) classes.push("italic");
        return (
          <div
            key={item.key}
            className={classes.join(" ")}
            title={item.title}
            onMouseDown={(event) => click(item, event)}
            onDoubleClick={() => {
              if (!item.disabled && !props.disabled) props.onActivate?.(item.key);
            }}
          >
            {props.onCheck && (
              <input
                type="checkbox"
                tabIndex={-1}
                checked={item.checked ?? false}
                disabled={props.disabled}
                onMouseDown={(event) => event.stopPropagation()}
                onChange={(event) => props.onCheck?.(item.key, event.target.checked)}
              />
            )}
            {item.color && <span className="chip" style={{ background: item.color }} />}
            <span className="list-text">{item.text}</span>
          </div>
        );
      })}
    </div>
  );
}

function Button(props: { children: ReactNode; onClick: () => void; enabled?: boolean; title?: string; wide?: boolean }) {
  return (
    <button
      type="button"
      className="button"
      disabled={props.enabled === false}
      title={props.title}
      onClick={props.onClick}
    >
      {props.children}
    </button>
  );
}

function OkCancel(props: { onOk: () => void; onCancel: () => void }) {
  return (
    <div className="buttons">
      <button type="button" className="button default" onClick={props.onOk}>
        OK
      </button>
      <button type="button" className="button" onClick={props.onCancel}>
        キャンセル
      </button>
    </div>
  );
}

/** 名前を 1 つ聞く（await できる TextPrompt）。 */
export function usePrompt() {
  const [state, setState] = useState<{
    title: string;
    label: string;
    initial: string;
    resolve: (text: string | null) => void;
  } | null>(null);
  const ask = (title: string, label: string, initial: string) =>
    new Promise<string | null>((resolve) => setState({ title, label, initial, resolve }));
  const element = state && (
    <TextPrompt
      title={state.title}
      label={state.label}
      initial={state.initial}
      onDone={(text) => {
        setState(null);
        state.resolve(text);
      }}
    />
  );
  return [element, ask] as const;
}

/** 色を選んでもらう（await できる ColorDialog）。 */
export function useColorChooser() {
  const [state, setState] = useState<{ title: string; initial: string; resolve: (c: string | null) => void } | null>(
    null,
  );
  const choose = (title: string, initial: string) =>
    new Promise<string | null>((resolve) => setState({ title, initial, resolve }));
  const element = state && (
    <ColorDialog
      title={state.title}
      initial={state.initial}
      onDone={(color) => {
        setState(null);
        state.resolve(color);
      }}
    />
  );
  return [element, choose] as const;
}

type Conflict = "overwrite" | "rename" | null;

/** 取り込むものと同じ名前があるとき（上書き・別の名前で追加・やめる）。 */
function useConflict() {
  const [state, setState] = useState<{ title: string; label: string; names: string[]; resolve: (c: Conflict) => void } | null>(
    null,
  );
  const askConflict = (title: string, label: string, names: string[]) =>
    new Promise<Conflict>((resolve) => setState({ title, label, names, resolve }));
  const done = (choice: Conflict) => {
    state?.resolve(choice);
    setState(null);
  };
  const element = state && <ConflictDialog {...state} onDone={done} />;
  return [element, askConflict] as const;
}

function ConflictDialog(props: { title: string; label: string; names: string[]; onDone: (c: Conflict) => void }) {
  const rename = useRef<HTMLButtonElement>(null);
  useEffect(() => rename.current?.focus(), []);
  return (
    <Dialog title={props.title} onClose={() => props.onDone(null)}>
      <div className="dialog-label">{conflictText(props.label, props.names)}</div>
      <div className="dialog-label">上書きすると、今の中身はファイルの中身に置き換わります。</div>
      <div className="buttons">
        <button type="button" className="button" onClick={() => props.onDone("overwrite")}>
          上書き
        </button>
        <button ref={rename} type="button" className="button default" onClick={() => props.onDone("rename")}>
          別の名前で追加
        </button>
        <button type="button" className="button" onClick={() => props.onDone(null)}>
          やめる
        </button>
      </div>
    </Dialog>
  );
}

const jsonFilters = (name: string) => [
  { name, extensions: ["json"] },
  { name: "すべてのファイル", extensions: ["*"] },
];

/** 開くファイルを選ぶ（folder があればそこから）。 */
export async function chooseOpenFile(
  title: string,
  folder: string,
  filters: { name: string; extensions: string[] }[],
): Promise<string | null> {
  const defaultPath = startPath(folder, await isDir(folder));
  const path = await open({ title, defaultPath, filters });
  return typeof path === "string" ? path : null;
}

/** 書き出すファイルを選ぶ。 */
export async function chooseSaveFile(
  title: string,
  folder: string,
  fileName: string,
  filters: { name: string; extensions: string[] }[],
): Promise<string | null> {
  const defaultPath = startPath(folder, await isDir(folder), fileName);
  return (await save({ title, defaultPath, filters })) ?? null;
}

const warn = (title: string, text: string) => message(text, { title, kind: "warning" });

/** 列セット・除外リストのファイルを読んで、今の一覧に足したものを返す（やめたら null）。 */
async function importSetsFrom(
  path: string,
  kind: SetsKind,
  existing: ColumnSet[],
  title: string,
  label: string,
  askConflict: (title: string, label: string, names: string[]) => Promise<Conflict>,
): Promise<{ sets: ColumnSet[]; count: number } | null> {
  let incoming: { sets: ColumnSet[]; conflicts: string[] };
  try {
    incoming = await importSets(path, kind, existing);
  } catch (error) {
    await warn(title, `読み込めませんでした。\n${String(error)}`);
    return null;
  }
  let overwrite = false;
  if (incoming.conflicts.length > 0) {
    const choice = await askConflict(title, label, incoming.conflicts);
    if (choice === null) return null;
    overwrite = choice === "overwrite";
  }
  return { sets: await mergeImportedSets(existing, incoming.sets, overwrite), count: incoming.sets.length };
}

// ---- 列の並び ----

export function PriorityDialog(props: { data: DialogData; onDone: (names: string[] | null) => void }) {
  const { data } = props;
  const j = data.japanese;
  const fixed = data.columns.slice(0, data.fixedCount);
  const columns = useMemo(() => unique(data.columns.slice(data.fixedCount)), [data]);
  const [chosen, setChosen] = useState(() => unique(data.priority.filter((n) => !fixed.includes(n))));
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [selChosen, setSelChosen] = useState<string[]>([]);
  const searchRef = useRef<HTMLInputElement>(null);
  useEffect(() => searchRef.current?.focus(), []);

  const chosenSet = new Set(chosen);
  const visible = columns.filter((n) => matchesSearch(search, n, j));
  const candidates = visible.filter((n) => !chosenSet.has(n));
  // 選んでいる候補が見えなくなったら、見えている先頭の候補を選ぶ
  const valid = picked.filter((n) => candidates.includes(n));
  const selection = valid.length > 0 ? valid : candidates.slice(0, 1);

  const add = () => {
    if (selection.length === 0) return;
    const names = columns.filter((n) => selection.includes(n));
    setChosen([...chosen, ...names]);
    setSelChosen([names[names.length - 1]]);
    setPicked([]);
    if (search) searchRef.current?.select(); // 続けて次の列を検索しやすくする
  };
  const remove = () => {
    const indexes = selChosen.map((n) => chosen.indexOf(n)).filter((i) => i >= 0);
    if (indexes.length === 0) return;
    const rest = chosen.filter((n) => !selChosen.includes(n));
    setChosen(rest);
    setSelChosen(rest.length > 0 ? [rest[Math.min(Math.min(...indexes), rest.length - 1)]] : []);
  };
  const move = (step: number) => {
    const name = selChosen[selChosen.length - 1];
    const index = name === undefined ? -1 : chosen.indexOf(name);
    const moved = moveItem(chosen, index, step);
    if (moved !== chosen) {
      setChosen(moved);
      setSelChosen([name]);
    }
  };
  const step = (delta: number) => {
    if (candidates.length === 0) return;
    const current = selection[selection.length - 1];
    const index = current === undefined ? -1 : candidates.indexOf(current);
    const next = index < 0 ? 0 : Math.max(0, Math.min(index + delta, candidates.length - 1));
    setPicked([candidates[next]]);
  };

  return (
    <Dialog
      title="列の並び"
      width={720}
      height={560}
      onClose={() => props.onDone(null)}
      onKeyDown={(event) => {
        if (event.ctrlKey && event.code === "KeyF") {
          event.preventDefault();
          searchRef.current?.focus();
          searchRef.current?.select();
        }
      }}
    >
      <div className="dialog-label">
        左の一覧から列を検索して追加すると、固定列のすぐ右に、右の一覧の順で並びます。設定は全タブ共通で、その列名がないファイルでは無視されます。
      </div>
      <div className="dialog-label">
        固定列: {fixed.length > 0 ? fixed.map((n) => columnLabel(n, j)).join("、") : "なし"}
      </div>
      <div className="pick-grid">
        <div>すべての列</div>
        <div />
        <div>優先列（この順で並ぶ）</div>
        <input
          ref={searchRef}
          className="edit"
          type="search"
          placeholder="列名・日本語名で検索（部分一致）  ↑↓で選択、Enterで追加"
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
              event.preventDefault();
              step(event.key === "ArrowDown" ? 1 : -1);
            } else if (event.key === "Enter") {
              event.preventDefault();
              add();
            }
          }}
        />
        <div />
        <ListBox
          className="span-2"
          multi
          items={chosen.map((n) => {
            const missing = !columns.includes(n);
            const label = columnLabel(n, j);
            return { key: n, text: missing ? `${label}（このファイルにはない列）` : label, italic: missing };
          })}
          selected={selChosen}
          onSelect={setSelChosen}
          onActivate={remove}
          onKeyDown={(event) => {
            if (event.key === "Delete") {
              event.preventDefault();
              remove();
            }
          }}
        />
        <ListBox
          multi
          items={visible.map((n) => ({
            key: n,
            text: chosenSet.has(n) ? `${columnLabel(n, j)}（追加済み）` : columnLabel(n, j),
            disabled: chosenSet.has(n),
          }))}
          selected={selection}
          onSelect={setPicked}
          onActivate={(key) => {
            setPicked([key]);
            const names = [key];
            setChosen([...chosen, ...names]);
            setSelChosen(names);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              add();
            }
          }}
        />
        <div className="middle">
          <Button onClick={add}>追加 →</Button>
        </div>
        <div>{search.trim() ? `${visible.length} / ${columns.length} 列` : `${columns.length} 列`}</div>
        <div />
        <div className="row">
          <Button onClick={() => move(-1)}>上へ</Button>
          <Button onClick={() => move(1)}>下へ</Button>
          <Button onClick={remove}>← 外す</Button>
          <span className="stretch" />
          <Button
            onClick={() => {
              setChosen([]);
              setSelChosen([]);
            }}
          >
            すべて外す
          </Button>
        </div>
      </div>
      <OkCancel onOk={() => props.onDone(chosen)} onCancel={() => props.onDone(null)} />
    </Dialog>
  );
}

// ---- 列セットの管理 ----

const EMPTY_GUIDE =
  "列セットはまだありません。\n「列セットのインポート…」でファイルから取り込むか、\n「列」→「今の並びを列セットに保存…」で作れます。";

export function ColumnSetsDialog(props: {
  data: DialogData;
  onDone: (sets: ColumnSet[] | null, folder: string) => void;
}) {
  const { data } = props;
  const [sets, setSets] = useState<ColumnSet[]>(() => data.columnSets.map((s) => ({ ...s, columns: [...s.columns] })));
  const [row, setRow] = useState(sets.length > 0 ? 0 : -1);
  const [status, setStatus] = useState("");
  const folder = useRef(data.setsFileFolder || data.lastFolder);
  const [prompt, ask] = usePrompt();
  const [conflict, askConflict] = useConflict();
  const current = data.priority;
  const has = row >= 0 && row < sets.length;
  const select = (next: ColumnSet[], index: number) => {
    setSets(next);
    setRow(next.length > 0 ? Math.max(0, Math.min(index, next.length - 1)) : -1);
  };

  const rename = async () => {
    if (!has) return;
    const name = (await ask("名前を変更", "セットの名前:", sets[row].name))?.trim() ?? "";
    if (!name || name === sets[row].name) return;
    if (findByName(sets, name) >= 0) {
      await warn("名前を変更", `「${name}」という名前のセットは既にあります。`);
      return;
    }
    select(
      sets.map((s, i) => (i === row ? { ...s, name } : s)),
      row,
    );
  };
  const exportAll = async () => {
    const title = "列セットのエクスポート";
    const path = await chooseSaveFile(title, folder.current, "列セット.json", jsonFilters("列セット"));
    if (path === null) return;
    try {
      await exportSets(path, "column", sets);
    } catch (error) {
      await warn(title, `書き出せませんでした。\n${String(error)}`);
      return;
    }
    folder.current = parentFolder(path);
    await message(`${sets.length} 個の列セットを書き出しました。\n${path}`, { title, kind: "info" });
  };
  const importFrom = async () => {
    const title = "列セットのインポート";
    const path = await chooseOpenFile(title, folder.current, jsonFilters("列セット"));
    if (path === null) return;
    const result = await importSetsFrom(path, "column", sets, title, "列セット", async (t, l, names) => {
      folder.current = parentFolder(path);
      return askConflict(t, l, names);
    });
    if (result === null) return;
    folder.current = parentFolder(path);
    select(result.sets, row);
    setStatus(`${baseName(path)} から ${result.count} 個の列セットを取り込みました。OK を押すと保存します。`);
  };

  const items: ListItem[] =
    sets.length > 0
      ? sets.map((s, i) => ({
          key: String(i),
          text: `${i + 1}. ${s.name}   [${i < MAX_SHORTCUT_SETS ? `Ctrl+${i + 1}` : "ショートカットなし"}]\n    ${describeColumns(s.columns)}`,
        }))
      : [{ key: "guide", text: EMPTY_GUIDE, disabled: true }];

  return (
    <Dialog title="列セットの管理" width={620} height={440} onClose={() => props.onDone(null, folder.current)}>
      <div className="dialog-label">
        上から {MAX_SHORTCUT_SETS} 個までのセットは Ctrl+1〜Ctrl+{MAX_SHORTCUT_SETS} で切り替えられます。Ctrl+0
        で優先列を外します。
      </div>
      <div className="side-body">
        <ListBox
          className="wrap"
          items={items}
          selected={has ? [String(row)] : []}
          onSelect={(keys) => setRow(Number(keys[0]))}
        />
        <div className="side-buttons">
          <Button enabled={has && row > 0} onClick={() => select(moveItem(sets, row, -1), row - 1)}>
            上へ
          </Button>
          <Button enabled={has && row < sets.length - 1} onClick={() => select(moveItem(sets, row, 1), row + 1)}>
            下へ
          </Button>
          <Button enabled={has} onClick={() => void rename()}>
            名前を変更…
          </Button>
          <Button
            enabled={has && current.length > 0}
            title={`今の優先列: ${describeColumns(current)}`}
            onClick={() => select(sets.map((s, i) => (i === row ? { ...s, columns: [...current] } : s)), row)}
          >
            今の並びで上書き
          </Button>
          <div className="gap" />
          <Button title="ファイルから列セットを取り込む" onClick={() => void importFrom()}>
            列セットのインポート…
          </Button>
          <Button
            enabled={sets.length > 0}
            title="一覧のすべての列セットをファイルに書き出す"
            onClick={() => void exportAll()}
          >
            列セットのエクスポート…
          </Button>
          <span className="stretch" />
          <Button
            enabled={has}
            onClick={() =>
              select(
                sets.filter((_, i) => i !== row),
                row,
              )
            }
          >
            削除
          </Button>
        </div>
      </div>
      {status && <div className="dialog-label">{status}</div>}
      <OkCancel onOk={() => props.onDone(sets, folder.current)} onCancel={() => props.onDone(null, folder.current)} />
      {prompt}
      {conflict}
    </Dialog>
  );
}

// ---- 除外リストの編集 ----

const EXCLUDE_LABEL = "除外リスト";
const DEFAULT_THRESHOLD = 90;

type RateSort = { column: "number" | "name" | "japanese" | "rate"; descending: boolean };

export function ExcludeDialog(props: {
  data: DialogData;
  rates: RateRow[];
  onDone: (result: { sets: ColumnSet[]; active: string; folder: string } | null) => void;
}) {
  const { data } = props;
  const j = data.japanese;
  const hasTable = data.columns.length > 0;
  const fixed = data.columns.slice(0, data.fixedCount);
  // 同じ名前の列は最初の列の変化率
  const rows = useMemo(() => {
    const seen = new Set<string>();
    return props.rates.filter((r) => !seen.has(r.name) && seen.add(r.name));
  }, [props.rates]);
  const rateOf = useMemo(() => new Map(rows.map((r) => [r.name, r.rate])), [rows]);

  const [sets, setSets] = useState<ColumnSet[]>(() => {
    const copied = data.excludeSets.map((s) => ({ ...s, columns: [...s.columns] }));
    return copied.length > 0 ? copied : [{ name: `${EXCLUDE_LABEL}1`, columns: [] }];
  });
  const [index, setIndex] = useState(() => Math.max(0, findByName(sets, data.activeExcludeSet)));
  const [excluded, setExcluded] = useState<Excluded[]>(() =>
    (sets[index]?.columns ?? []).map((name) => ({ name, checked: true })),
  );
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [selExcluded, setSelExcluded] = useState<string[]>([]);
  const [sort, setSort] = useState<RateSort>({ column: "rate", descending: true });
  const [threshold, setThreshold] = useState(DEFAULT_THRESHOLD);
  const [status, setStatus] = useState("");
  const folder = useRef(data.setsFileFolder);
  const searchRef = useRef<HTMLInputElement>(null);
  const [prompt, ask] = usePrompt();
  const [conflict, askConflict] = useConflict();
  useEffect(() => searchRef.current?.focus(), []);

  const has = index >= 0 && index < sets.length;
  /** 右の一覧（チェックの付いた列）を、表示中の除外リストに書き戻したもの。 */
  const stored = (): ColumnSet[] =>
    sets.map((s, i) => (i === index ? { ...s, columns: excluded.filter((e) => e.checked).map((e) => e.name) } : s));
  const show = (next: ColumnSet[], select: number) => {
    const chosen = next.length > 0 ? Math.max(0, Math.min(select, next.length - 1)) : -1;
    setSets(next);
    setIndex(chosen);
    setExcluded(chosen >= 0 ? next[chosen].columns.map((name) => ({ name, checked: true })) : []);
    setSelExcluded([]);
  };

  const used = new Set(excluded.map((e) => e.name));
  const sorted = useMemo(() => {
    const key = (r: RateRow): number | string =>
      sort.column === "number"
        ? r.index
        : sort.column === "rate"
          ? r.rate
          : sort.column === "name"
            ? r.name.toLowerCase()
            : (j[r.name] ?? "");
    // 同じ値なら元の順のまま（Qt の並べ替えと同じ）
    const sign = sort.descending ? -1 : 1;
    return [...rows].sort((a, b) => {
      const [x, y] = [key(a), key(b)];
      return x < y ? -sign : x > y ? sign : 0;
    });
  }, [rows, sort, j]);
  const visible = sorted.filter((r) => matchesSearch(search, r.name, j));
  const selectable = visible.filter((r) => !used.has(r.name)).map((r) => r.name);

  const add = () => {
    if (!has) return;
    let names = selectable.filter((n) => picked.includes(n));
    if (names.length === 0 && search.trim()) names = selectable.slice(0, 1); // 検索して Enter なら先頭の列
    if (names.length === 0) return;
    setExcluded([...excluded, ...names.map((name) => ({ name, checked: true }))]);
    setPicked([]);
    setSelExcluded([names[names.length - 1]]);
    if (search) searchRef.current?.select();
  };
  const remove = () => {
    const indexes = selExcluded.map((n) => excluded.findIndex((e) => e.name === n)).filter((i) => i >= 0);
    if (indexes.length === 0) return;
    const rest = excluded.filter((e) => !selExcluded.includes(e.name));
    setExcluded(rest);
    setSelExcluded(rest.length > 0 ? [rest[Math.min(Math.min(...indexes), rest.length - 1)].name] : []);
  };
  const detect = () => {
    if (!has) return;
    const result = autoDetect(rows, threshold, excluded);
    setExcluded(result.excluded);
    setStatus(
      result.added.length > 0
        ? `変化率 ${threshold}% 以上の ${result.added.length} 列を入れました。除外しない列はチェックを外してください。`
        : `変化率 ${threshold}% 以上の列で、新しく入れる列はありません。`,
    );
  };

  const askName = async (title: string, initial: string) => {
    const name = (await ask(title, "除外リストの名前:", initial))?.trim() ?? "";
    return name || null;
  };
  const newSet = async () => {
    const title = "除外リストの新規作成";
    const name = await askName(title, nextNumberedName(sets, EXCLUDE_LABEL));
    if (name === null) return;
    if (findByName(sets, name) >= 0) {
      await warn(title, `「${name}」という名前は既にあります。`);
      return;
    }
    const next = [...stored(), { name, columns: [] }];
    show(next, next.length - 1);
  };
  const renameSet = async () => {
    if (!has) return;
    const name = await askName("名前を変更", sets[index].name);
    if (name === null || name === sets[index].name) return;
    if (findByName(sets, name) >= 0) {
      await warn("名前を変更", `「${name}」という名前は既にあります。`);
      return;
    }
    setSets(sets.map((s, i) => (i === index ? { ...s, name } : s)));
  };
  const exportAll = async () => {
    const title = "除外リストのエクスポート";
    const path = await chooseSaveFile(title, folder.current, "除外リスト.json", jsonFilters(EXCLUDE_LABEL));
    if (path === null) return;
    const all = stored();
    try {
      await exportSets(path, "exclude", all);
    } catch (error) {
      await warn(title, `書き出せませんでした。\n${String(error)}`);
      return;
    }
    folder.current = parentFolder(path);
    setStatus(`${all.length} 個の除外リストを書き出しました: ${path}`);
  };
  const importFrom = async () => {
    const title = "除外リストのインポート";
    const path = await chooseOpenFile(title, folder.current, jsonFilters(EXCLUDE_LABEL));
    if (path === null) return;
    const all = stored();
    const activeName = has ? sets[index].name : "";
    const result = await importSetsFrom(path, "exclude", all, title, EXCLUDE_LABEL, (t, l, names) => {
      folder.current = parentFolder(path);
      return askConflict(t, l, names);
    });
    if (result === null) return;
    folder.current = parentFolder(path);
    show(result.sets, Math.max(0, findByName(result.sets, activeName)));
    setStatus(`${baseName(path)} から ${result.count} 個の除外リストを取り込みました。OK を押すと保存します。`);
  };

  const accept = () => {
    const all = stored();
    props.onDone({ sets: all, active: has ? all[index].name : "", folder: folder.current });
  };
  const checkedCount = excluded.filter((e) => e.checked).length;
  const header = (column: RateSort["column"], text: string, className = "") => (
    <span
      className={`sort ${className}`}
      onMouseDown={(event) => {
        event.stopPropagation();
        setSort(sort.column === column ? { column, descending: !sort.descending } : { column, descending: column === "rate" });
      }}
    >
      {text}
      {sort.column === column ? (sort.descending ? " ▼" : " ▲") : ""}
    </span>
  );
  const rateClass = data.hasNames ? "rates" : "rates no-names";

  return (
    <Dialog
      title="除外リストの編集"
      width={920}
      height={620}
      onClose={() => props.onDone(null)}
      onKeyDown={(event) => {
        if (event.ctrlKey && event.code === "KeyF") {
          event.preventDefault();
          searchRef.current?.focus();
          searchRef.current?.select();
        }
      }}
    >
      <div className="dialog-label">
        「変化した行だけ」（Ctrl+D）は、すぐ上の行から値が変わった行（と先頭の行）だけを表示します。ここで選んだ列は、変わっていても比べません。毎回変わる列（時刻・カウンタなど）を入れてください。除外リストは全タブ共通で、その列名がないファイルでは無視されます。
      </div>
      <div className="row">
        <span>除外リスト:</span>
        <select
          className="combo stretch"
          value={String(index)}
          onChange={(event) => {
            const next = Number(event.target.value);
            show(stored(), next);
          }}
        >
          {sets.map((s, i) => (
            <option key={i} value={String(i)}>
              {s.name}
            </option>
          ))}
        </select>
        <Button onClick={() => void newSet()}>新規…</Button>
        <Button enabled={has} onClick={() => void renameSet()}>
          名前を変更…
        </Button>
        <Button enabled={has && index > 0} onClick={() => show(moveItem(stored(), index, -1), index - 1)}>
          前へ
        </Button>
        <Button enabled={has && index < sets.length - 1} onClick={() => show(moveItem(stored(), index, 1), index + 1)}>
          後へ
        </Button>
        <Button enabled={has} onClick={() => show(sets.filter((_, i) => i !== index), index)}>
          削除
        </Button>
      </div>
      <div className="dialog-label">
        固定列（いつも比べない）: {fixed.length > 0 ? fixed.map((n) => columnLabel(n, j)).join("、") : "なし"}
      </div>
      <div className="pick-grid exclude-grid">
        <div>今のタブの列</div>
        <div />
        <div>除外する列（チェックの付いた列だけ保存）</div>
        <input
          ref={searchRef}
          className="edit"
          type="search"
          placeholder="列名・日本語名で検索（部分一致）  Enterで追加"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              add();
            }
          }}
        />
        <div />
        <ListBox
          className="span-2"
          multi
          disabled={!has}
          items={excluded.map((e) => {
            const rate = rateOf.get(e.name);
            const label = columnLabel(e.name, j);
            return {
              key: e.name,
              text: rate === undefined ? `${label}（このファイルにはない列）` : `${label}   ${formatRate(rate)}`,
              italic: rate === undefined,
              checked: e.checked,
            };
          })}
          selected={selExcluded}
          onSelect={setSelExcluded}
          onCheck={(key, on) => setExcluded(excluded.map((e) => (e.name === key ? { ...e, checked: on } : e)))}
          onActivate={remove}
          onKeyDown={(event) => {
            if (event.key === "Delete") {
              event.preventDefault();
              remove();
            }
          }}
        />
        <ListBox
          className={rateClass}
          multi
          header={
            <div className="list-header">
              {header("number", "#", "number")}
              {header("name", "列名")}
              {data.hasNames && header("japanese", "日本語名")}
              {header("rate", "変化率", "number")}
            </div>
          }
          items={visible.map((r) => ({
            key: r.name,
            text: (
              <>
                <span className="number">{r.index + 1}</span>
                <span>{used.has(r.name) ? `${r.name}（除外済み）` : r.name}</span>
                {data.hasNames && <span>{j[r.name] ?? ""}</span>}
                <span className="number">{formatRate(r.rate)}</span>
              </>
            ),
            disabled: used.has(r.name),
          }))}
          selected={picked.filter((n) => selectable.includes(n))}
          onSelect={setPicked}
          onActivate={(key) => {
            if (!has) return;
            setExcluded([...excluded, { name: key, checked: true }]);
            setPicked([]);
            setSelExcluded([key]);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              add();
            }
          }}
        />
        <div className="middle">
          <Button enabled={has} onClick={add}>
            追加 →
          </Button>
        </div>
        <div>{search.trim() ? `${visible.length} / ${rows.length} 列` : `${rows.length} 列`}</div>
        <div />
        <div>
          {checkedCount} 列を除外（一覧に {excluded.length} 列）
        </div>
        <div className="dialog-label">
          {hasTable
            ? `変化率は今のタブ（${data.fileName}）のもの。見出しをクリックで並べ替え。`
            : "タブを開いていないので、列の一覧と変化率はありません。"}
        </div>
        <div />
        <div className="row">
          <Button enabled={has} onClick={remove}>
            ← 外す
          </Button>
          <span className="stretch" />
          <Button
            enabled={has}
            onClick={() => {
              setExcluded([]);
              setSelExcluded([]);
            }}
          >
            すべて外す
          </Button>
        </div>
        <div className="row">
          <span>変化率が</span>
          <input
            className="edit spin"
            type="number"
            min={1}
            max={100}
            value={threshold}
            onChange={(event) => setThreshold(Math.max(1, Math.min(100, Number(event.target.value) || 1)))}
          />
          <span>% 以上の列を</span>
          <Button
            enabled={has && rows.length > 0}
            title="変化率が基準以上の列を、チェック付きで右の一覧に入れる"
            onClick={detect}
          >
            自動検出 →
          </Button>
        </div>
      </div>
      <div className="row">
        <Button title="ファイルから除外リストを取り込む" onClick={() => void importFrom()}>
          インポート…
        </Button>
        <Button enabled={sets.length > 0} title="すべての除外リストをファイルに書き出す" onClick={() => void exportAll()}>
          エクスポート…
        </Button>
        <span className="stretch dialog-label">{status}</span>
        <OkCancel onOk={accept} onCancel={() => props.onDone(null)} />
      </div>
      {prompt}
      {conflict}
    </Dialog>
  );
}

// ---- 色のルール ----

type EditCondition = Condition & { id: number };
type EditRule = Omit<ColorRule, "conditions"> & { conditions: EditCondition[] };

let nextConditionId = 1;
const withIds = (rule: ColorRule): EditRule => ({
  ...rule,
  conditions: rule.conditions.map((c) => ({ ...c, id: nextConditionId++ })),
});
const withoutIds = (rule: EditRule): ColorRule => ({
  ...rule,
  conditions: rule.conditions.map(({ column, op, value, value2 }) => ({ column, op, value, value2 })),
});

export function ColorRulesDialog(props: { data: DialogData; onDone: (rules: ColorRule[] | null) => void }) {
  const { data } = props;
  const operators = data.operators;
  const columns = useMemo(() => unique(data.columns), [data]);
  const labels = useMemo(() => columns.map((c) => columnLabel(c, data.japanese)), [columns, data]);
  const labelToColumn = useMemo(() => new Map(labels.map((l, i) => [l, columns[i]])), [labels, columns]);
  const [rules, setRules] = useState<EditRule[]>(() => data.colorRules.map(withIds));
  const [row, setRow] = useState(rules.length > 0 ? 0 : -1);
  const [nameText, setNameText] = useState(rules[0]?.name ?? "");
  const [colorChooser, chooseColor] = useColorChooser();
  const nameRef = useRef<HTMLInputElement>(null);
  const rule = row >= 0 && row < rules.length ? rules[row] : null;

  const select = (next: EditRule[], index: number) => {
    const chosen = next.length > 0 ? Math.max(0, Math.min(index, next.length - 1)) : -1;
    setRules(next);
    setRow(chosen);
    setNameText(chosen >= 0 ? next[chosen].name : "");
  };
  const update = (change: (r: EditRule) => EditRule) => {
    if (rule === null) return;
    setRules(rules.map((r, i) => (i === row ? change(r) : r)));
  };
  const updateCondition = (id: number, change: Partial<Condition>) =>
    update((r) => ({ ...r, conditions: r.conditions.map((c) => (c.id === id ? { ...c, ...change } : c)) }));

  return (
    <Dialog title="色のルール" width={980} height={560} onClose={() => props.onDone(null)}>
      <div className="dialog-label">
        条件をすべて満たす行（AND）か、どれか 1 つを満たす行（OR）に、ルールの色をつけます。複数のルールに当てはまる行は、一覧で上にあるルールの色になります。ルールは全タブ共通で、条件の列がないファイルでは使いません。手で色をつけた行は、その色が優先されます。
      </div>
      <datalist id="rule-columns">
        {labels.map((l) => (
          <option key={l} value={l} />
        ))}
      </datalist>
      <div className="rules-body">
        <div className="rules-left">
          <div>ルール（上ほど優先、チェックでオン／オフ）</div>
          <ListBox
            items={rules.map((r, i) => ({
              key: String(i),
              text: r.name,
              color: r.color,
              checked: r.enabled,
              title: describeRule(withoutIds(r), operators),
            }))}
            selected={rule ? [String(row)] : []}
            onSelect={(keys) => select(rules, Number(keys[0]))}
            onCheck={(key, on) => setRules(rules.map((r, i) => (i === Number(key) ? { ...r, enabled: on } : r)))}
          />
          <div className="button-grid">
            <Button
              onClick={() => {
                const next = [...rules, withIds(newRule(rules, columns))];
                select(next, next.length - 1);
                requestAnimationFrame(() => {
                  nameRef.current?.focus();
                  nameRef.current?.select();
                });
              }}
            >
              追加
            </Button>
            <Button
              onClick={() => {
                if (rule === null) return;
                const clone = withIds({ ...withoutIds(rule), name: `${rule.name}のコピー` });
                select([...rules.slice(0, row + 1), clone, ...rules.slice(row + 1)], row + 1);
              }}
            >
              複製
            </Button>
            <Button onClick={() => moveItem(rules, row, -1) !== rules && select(moveItem(rules, row, -1), row - 1)}>
              上へ
            </Button>
            <Button onClick={() => moveItem(rules, row, 1) !== rules && select(moveItem(rules, row, 1), row + 1)}>
              下へ
            </Button>
            <Button onClick={() => rule && select(rules.filter((_, i) => i !== row), row)}>削除</Button>
          </div>
        </div>
        <fieldset className="rule-editor" disabled={rule === null}>
          <legend>ルールの内容</legend>
          <div className="form">
            <label>名前</label>
            <input
              ref={nameRef}
              className="edit"
              value={nameText}
              onChange={(event) => {
                setNameText(event.target.value);
                update((r) => ({ ...r, name: event.target.value.trim() || "ルール" }));
              }}
            />
            <label>色</label>
            <div className="row">
              <span
                className="color-sample"
                style={rule ? { background: rule.color, color: textColorFor(rule.color) } : undefined}
              >
                サンプル 123
              </span>
              <Button
                onClick={() => {
                  if (rule === null) return;
                  void chooseColor("色を選ぶ", rule.color).then((color) => {
                    if (color !== null) update((r) => ({ ...r, color }));
                  });
                }}
              >
                色を選ぶ…
              </Button>
            </div>
          </div>
          <div className="match-mode">
            条件
            <select
              className="combo"
              value={rule?.match_any ? "any" : "all"}
              disabled={!rule}
              onChange={(event) => update((r) => ({ ...r, match_any: event.target.value === "any" }))}
            >
              <option value="all">すべてを満たす行（かつ）</option>
              <option value="any">どれか 1 つを満たす行（または）</option>
            </select>
            に色をつける
          </div>
          <div className="conditions">
            {rule?.conditions.map((c) => {
              const count = valueCount(c.op, operators);
              return (
                <div className="condition" key={c.id}>
                  <input
                    className="edit"
                    list="rule-columns"
                    title="列名（入力すると、列名・日本語名の部分一致で候補を出す）"
                    defaultValue={columnLabel(c.column, data.japanese)}
                    onChange={(event) =>
                      updateCondition(c.id, {
                        column: labelToColumn.get(event.target.value) ?? event.target.value.trim(),
                      })
                    }
                  />
                  <input
                    className="edit"
                    placeholder={count === 2 ? "下限" : "値"}
                    style={{ visibility: count >= 1 ? "visible" : "hidden" }}
                    value={c.value}
                    onChange={(event) => updateCondition(c.id, { value: event.target.value })}
                  />
                  <span style={{ visibility: count === 2 ? "visible" : "hidden" }}>〜</span>
                  <input
                    className="edit value2"
                    placeholder="上限"
                    style={{ visibility: count === 2 ? "visible" : "hidden" }}
                    value={c.value2}
                    onChange={(event) => updateCondition(c.id, { value2: event.target.value })}
                  />
                  <select
                    className="combo"
                    value={c.op}
                    onChange={(event) => updateCondition(c.id, { op: event.target.value })}
                  >
                    {operators.map((o) => (
                      <option key={o.op} value={o.op}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="button small"
                    title="この条件を消す"
                    onClick={() => update((r) => ({ ...r, conditions: r.conditions.filter((x) => x.id !== c.id) }))}
                  >
                    ×
                  </button>
                </div>
              );
            })}
          </div>
          <div className="row">
            <Button
              onClick={() =>
                update((r) => {
                  const column = r.conditions[r.conditions.length - 1]?.column ?? columns[0] ?? "";
                  return { ...r, conditions: [...r.conditions, { ...newCondition(column), id: nextConditionId++ }] };
                })
              }
            >
              条件を追加
            </Button>
          </div>
          <div className="dialog-label">
            {rule ? `この行に色がつきます: ${describeRule(withoutIds(rule), operators)}` : "「追加」でルールを作ってください。"}
          </div>
        </fieldset>
      </div>
      <OkCancel onOk={() => props.onDone(rules.map(withoutIds))} onCancel={() => props.onDone(null)} />
      {colorChooser}
    </Dialog>
  );
}
