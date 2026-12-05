// ツールバー（表を見ながらよく使うものだけ。すべての機能はメニューバーにある）とタブ。
import { type RefObject, useEffect, useRef } from "react";

import type { ColorCount, Snapshot } from "./api";
import { toggleColor } from "./editing";
import type { Command } from "./keys";
import { formatCount } from "./layout";

interface ToolbarProps {
  snapshot: Snapshot;
  filterText: string;
  onFilterText: (text: string) => void;
  onFilterFlush: () => void;
  filterRef: RefObject<HTMLInputElement>;
  jumpRef: RefObject<HTMLInputElement>;
  onJump: (text: string) => void;
  onCommand: (command: Command) => void;
  onExclude: (name: string) => void;
  /** 色の絞り込みの一覧を開いているか（メニューの「色で絞り込む…」でも開く） */
  colorOpen: boolean;
  onColorOpen: (open: boolean) => void;
  /** 残す色を決める（null で絞り込みをやめる） */
  onColorFilter: (colors: string[] | null) => void;
}

function Swatch({ color }: { color: string }) {
  return <span className={color ? "color-chip" : "color-chip none"} style={color ? { background: color } : undefined} />;
}

/** 色の絞り込み: ボタンを押すと、今の表にある色と行数の一覧を出す。チェックした色の行だけを残す。 */
function ColorFilter(props: {
  colors: ColorCount[];
  on: boolean;
  enabled: boolean;
  open: boolean;
  onOpen: (open: boolean) => void;
  onChange: (colors: string[] | null) => void;
}) {
  const { colors, open, onOpen } = props;
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (!box.current?.contains(event.target as Node)) onOpen(false);
    };
    window.addEventListener("mousedown", close);
    box.current?.querySelector<HTMLElement>(".color-list input, .color-list button")?.focus();
    return () => window.removeEventListener("mousedown", close);
  }, [open, onOpen]);
  const checked = colors.filter((c) => c.checked);
  return (
    <span
      className="color-filter"
      ref={box}
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) {
          event.preventDefault();
          event.stopPropagation();
          onOpen(false);
        }
      }}
    >
      <button
        type="button"
        className={props.on ? "tool on" : "tool"}
        title="行の色で絞り込む（チェックした色の行だけを表示する。補助 CSV の行はいつも残す）"
        aria-haspopup="true"
        aria-expanded={open}
        disabled={!props.enabled}
        onClick={() => onOpen(!open)}
      >
        色:{" "}
        {props.on ? (
          checked.map((c) => <Swatch key={c.color} color={c.color} />)
        ) : (
          "すべて"
        )}{" "}
        ▾
      </button>
      {open && (
        <div className="color-list" role="dialog" aria-label="色で絞り込む">
          <button type="button" className="tool all" disabled={!props.on} onClick={() => props.onChange(null)}>
            すべて表示（絞り込みをやめる）
          </button>
          {colors.length === 0 && <div className="empty">行がありません</div>}
          {colors.map((c) => (
            <label key={c.color} className="color-item" title={c.color || "色のない行"}>
              <input type="checkbox" checked={c.checked} onChange={() => props.onChange(toggleColor(colors, c.color))} />
              <Swatch color={c.color} />
              <span className="name">{c.label}</span>
              <span className="count">{formatCount(c.count)} 行</span>
            </label>
          ))}
        </div>
      )}
    </span>
  );
}

function Toggle(props: { label: string; tip: string; on: boolean; enabled?: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      className={props.on ? "tool on" : "tool"}
      title={props.tip}
      aria-pressed={props.on}
      disabled={props.enabled === false}
      onClick={props.onClick}
    >
      {props.label}
    </button>
  );
}

export function Toolbar(props: ToolbarProps) {
  const { snapshot: s, onCommand } = props;
  const fileLabel = s.fileLabel;
  return (
    <div className="toolbar">
      <button type="button" className="tool" title={`${fileLabel} が入ったフォルダを開く (Ctrl+O)`} onClick={() => onCommand("open")}>
        フォルダを開く…
      </button>
      <button
        type="button"
        className="tool"
        title="フォルダを読み直し、増えた・消えたファイルも反映する (F5)"
        disabled={s.folder === null}
        onClick={() => onCommand("reload")}
      >
        再読み込み
      </button>
      <span className="sep" />

      <button
        type="button"
        className="tool"
        title="固定列の右に優先して並べる列を選ぶ"
        disabled={s.table === null}
        onClick={() => onCommand("editColumns")}
      >
        列の並び…
      </button>
      <label className="caption">列セット:</label>
      <select
        className="combo set-combo"
        title="優先列の並びを切り替える（Ctrl+1〜Ctrl+9、Ctrl+0 で優先列なし）"
        value={String(s.setIndex)}
        onChange={(event) => {
          const index = Number(event.target.value);
          onCommand(index === 0 ? "setNone" : `set:${index - 1}`);
          event.target.blur();
        }}
      >
        {s.setIndex === -1 && (
          <option value="-1" hidden>
            （未保存の並び）
          </option>
        )}
        <option value="0">優先列なし{"   "}Ctrl+0</option>
        {s.columnSets.map((set, i) => (
          <option key={i} value={String(i + 1)} title={set.tip}>
            {set.name}
            {set.key ? `   ${set.key}` : ""}
          </option>
        ))}
      </select>
      <Toggle
        label="列セットの列だけ"
        tip="固定列と今の優先列（列セット）だけを表示し、残りの列を隠す (Ctrl+E)"
        on={s.onlyPriority}
        enabled={s.onlyPriorityEnabled}
        onClick={() => onCommand("onlyPriority")}
      />
      <span className="sep" />

      <label className="caption">列名:</label>
      <input
        ref={props.filterRef}
        className="edit filter"
        type="search"
        placeholder="列名・日本語名で列を絞り込む  Ctrl+F"
        value={props.filterText}
        onChange={(event) => props.onFilterText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") props.onFilterFlush();
        }}
      />
      <span className="sep" />

      <Toggle
        label="変化した行だけ"
        tip="すぐ上の行から値が変わった行（と先頭の行）だけを表示する (Ctrl+D)"
        on={s.changeFilter}
        onClick={() => onCommand("changeFilter")}
      />
      <Toggle
        label="変化したセルを強調"
        tip="すぐ上の行から値が変わったセルを「変化した行だけ」と同じように強調する。行は減らさない (Ctrl+Shift+D)"
        on={s.changeHighlight}
        onClick={() => onCommand("changeHighlight")}
      />
      <label className="caption">除外:</label>
      <select
        className="combo exclude-combo"
        title="変化した行だけ・変化したセルの強調で比べない列（除外リスト）を選ぶ"
        value={String(s.excludeIndex)}
        onChange={(event) => {
          event.target.blur();
          if (event.target.value === "edit") {
            onCommand("editExclude");
            return;
          }
          const index = Number(event.target.value);
          props.onExclude(index === 0 ? "" : s.excludeSets[index - 1].name);
        }}
      >
        <option value="0" title="固定列のほかは全列を比べる">
          除外なし
        </option>
        {s.excludeSets.map((set, i) => (
          <option key={i} value={String(i + 1)} title={set.tip}>
            {set.name}
          </option>
        ))}
        <option disabled>──────────</option>
        <option value="edit">除外リストを編集…</option>
      </select>
      <span className="sep" />

      <ColorFilter
        colors={s.table?.colors ?? []}
        on={s.table?.colorFilterOn ?? false}
        enabled={s.table !== null}
        open={props.colorOpen && s.table !== null}
        onOpen={props.onColorOpen}
        onChange={props.onColorFilter}
      />
      <span className="sep" />

      <Toggle
        label="補助 CSV を差し込む"
        tip={s.auxTip}
        on={s.auxOn}
        enabled={s.auxEnabled}
        onClick={() => onCommand("aux")}
      />
      <Toggle
        label="全部つなげて表示"
        tip="全ファイルを番号の順に縦につなげて 1 つの表にする。タブは隠す (Ctrl+Shift+A)"
        on={s.combinedOn}
        enabled={s.combinedEnabled}
        onClick={() => onCommand("combined")}
      />
      <span className="sep" />

      <label className="caption">番号へ移動:</label>
      <input
        ref={props.jumpRef}
        className="edit jump"
        inputMode="numeric"
        maxLength={9}
        placeholder="番号"
        title="番号を入力して Enter (Ctrl+G)"
        onChange={(event) => {
          // 数字だけ（Python 版の QIntValidator と同じ）
          event.target.value = event.target.value.replace(/[^0-9]/g, "");
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter") props.onJump(event.currentTarget.value);
        }}
      />
    </div>
  );
}

interface TabBarProps {
  snapshot: Snapshot;
  onSelect: (index: number) => void;
}

/** 番号のタブ。入りきらなければ横にスクロールする（ホイールでも）。 */
export function TabBar({ snapshot, onSelect }: TabBarProps) {
  const bar = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bar.current?.querySelector(".tab.selected")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [snapshot.tabIndex, snapshot.tabs]);
  if (!snapshot.showTabs || snapshot.tabs.length === 0) return null;
  return (
    <div
      className="tabs"
      ref={bar}
      onWheel={(event) => {
        if (bar.current) bar.current.scrollLeft += event.deltaY;
      }}
    >
      {snapshot.tabs.map((tab, i) => (
        <button
          key={tab.key}
          type="button"
          className={i === snapshot.tabIndex ? "tab selected" : "tab"}
          title={tab.name}
          onMouseDown={(event) => {
            event.preventDefault(); // 表からフォーカスを奪わない
            if (i !== snapshot.tabIndex) onSelect(i);
          }}
        >
          {tab.number}
        </button>
      ))}
    </div>
  );
}
