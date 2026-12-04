// 画面の中に出す小さな窓（名前の入力・ショートカットの一覧・つなげている間の進み具合）。
import type React from "react";
import { type ReactNode, useEffect, useRef, useState } from "react";

/** 窓の枠。Esc で閉じる。width・height を渡すと、その大きさ（画面に入りきらなければ縮める）。 */
export function Dialog(props: {
  title: string;
  children: ReactNode;
  onClose: () => void;
  className?: string;
  width?: number;
  height?: number;
  onKeyDown?: (event: React.KeyboardEvent) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  // 中の欄にフォーカスがなければ窓そのものに（Esc で閉じられるように）
  useEffect(() => {
    if (!box.current?.contains(document.activeElement)) box.current?.focus();
  }, []);
  return (
    <div
      className="overlay"
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.stopPropagation();
          props.onClose();
          return;
        }
        props.onKeyDown?.(event);
      }}
    >
      <div
        ref={box}
        tabIndex={-1}
        className={`dialog ${props.className ?? ""}`}
        role="dialog"
        aria-label={props.title}
        style={{ width: props.width, height: props.height }}
      >
        <div className="dialog-title">{props.title}</div>
        {props.children}
      </div>
    </div>
  );
}

/** 文字を 1 つ入れてもらう（Qt の QInputDialog.getText と同じ）。 */
export function TextPrompt(props: {
  title: string;
  label: string;
  initial: string;
  onDone: (text: string | null) => void;
}) {
  const [text, setText] = useState(props.initial);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    input.current?.focus();
    input.current?.select();
  }, []);
  return (
    <Dialog title={props.title} onClose={() => props.onDone(null)}>
      <div className="dialog-label">{props.label}</div>
      <input
        ref={input}
        className="edit dialog-edit"
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") props.onDone(text);
        }}
      />
      <div className="buttons">
        <button type="button" className="button default" onClick={() => props.onDone(text)}>
          OK
        </button>
        <button type="button" className="button" onClick={() => props.onDone(null)}>
          キャンセル
        </button>
      </div>
    </Dialog>
  );
}

/** 操作とショートカットの一覧（Python 版の SHORTCUTS と同じ）。 */
export const SHORTCUTS: [string, [string, string][]][] = [
  ["ファイル", [["Ctrl+O", "フォルダを開く"], ["F5", "再読み込み"], ["Ctrl+Q", "終了"]]],
  [
    "表示",
    [
      ["Ctrl++ / Ctrl+; / Ctrl+ホイール上", "文字を大きく"],
      ["Ctrl+- / Ctrl+ホイール下", "文字を小さく"],
      ["Ctrl+F", "列名フィルタ欄へ（列名・日本語名に含む列だけを表示）"],
      ["Ctrl+D", "変化した行だけ表示（オン／オフ）"],
      ["Ctrl+Shift+D", "変化したセルを強調（オン／オフ。行は減らさない）"],
      ["Ctrl+R", "補助 CSV を差し込む（オン／オフ）"],
      ["Ctrl+Shift+A", "全部つなげて表示（オン／オフ）"],
      ["Ctrl+G", "番号へ移動の欄へ（全部つなげて表示中は、そのファイルの先頭の行へ）"],
      ["Ctrl+Tab / Ctrl+PgDn", "次のタブ（全部つなげて表示中は、次のファイルの先頭の行へ）"],
      ["Ctrl+Shift+Tab / Ctrl+PgUp", "前のタブ（全部つなげて表示中は、前のファイルの先頭の行へ）"],
    ],
  ],
  [
    "列",
    [
      ["Ctrl+1〜Ctrl+9", "列セットを切り替え（上から 9 個）"],
      ["Ctrl+0", "優先列なし"],
      ["Ctrl+E", "列セットの列だけ表示（オン／オフ）"],
      ["列見出しを右クリック", "優先表示に追加・解除"],
    ],
  ],
  [
    "表",
    [
      ["Ctrl+C", "選択範囲をタブ区切りでコピー"],
      ["Ctrl+A", "すべて選択"],
      ["行番号をクリック", "行を選択（Ctrl / Shift で複数）"],
      ["セルを右クリック", "セルのコピー、行に色をつける"],
      ["xlsm をドロップ", "試験パターン取り込み（列を優先列にし、時刻の行に色をつける）"],
    ],
  ],
  ["設定", [["Ctrl+,", "設定画面"], ["F1", "この一覧"]]],
];

export function ShortcutsDialog(props: { onClose: () => void }) {
  const ok = useRef<HTMLButtonElement>(null);
  useEffect(() => ok.current?.focus(), []);
  return (
    <Dialog title="操作とショートカットの一覧" onClose={props.onClose} className="shortcuts">
      <div className="shortcut-list">
        {SHORTCUTS.map(([group, rows]) => (
          <div key={group}>
            <h4>{group}</h4>
            <table>
              <tbody>
                {rows.map(([key, what]) => (
                  <tr key={key}>
                    <td className="key">{key}</td>
                    <td>{what}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
      </div>
      <div className="buttons">
        <button ref={ok} type="button" className="button default" onClick={props.onClose}>
          OK
        </button>
      </div>
    </Dialog>
  );
}

/** 全部つなげている間の進み具合と「中止」（Python 版と同じく 0.3 秒たってから出す）。 */
export function CombineProgress(props: { done: number; total: number; onCancel: () => void }) {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setShown(true), 300);
    return () => window.clearTimeout(timer);
  }, []);
  if (!shown) return null;
  return (
    <Dialog title="全部つなげて表示" onClose={props.onCancel}>
      <div className="dialog-label">ファイルを読み込んでつなげています…</div>
      <progress max={Math.max(1, props.total)} value={props.done} />
      <div className="buttons">
        <button type="button" className="button" onClick={props.onCancel}>
          中止
        </button>
      </div>
    </Dialog>
  );
}

/** Qt の QColorDialog の「基本の色」（Python 版で色を選ぶときに出る 48 色）。 */
export const BASIC_COLORS = [
  "#ff8080", "#ffff80", "#80ff80", "#00ff80", "#80ffff", "#0080ff", "#ff80c0", "#ff80ff",
  "#ff0000", "#ffff00", "#80ff00", "#00ff40", "#00ffff", "#0080c0", "#8080c0", "#ff00ff",
  "#804040", "#ff8040", "#00ff00", "#008080", "#004080", "#8080ff", "#800040", "#ff0080",
  "#800000", "#ff8000", "#008000", "#008040", "#0000ff", "#0000a0", "#800080", "#8000ff",
  "#400000", "#804000", "#004000", "#004040", "#000080", "#000040", "#400040", "#400080",
  "#000000", "#808000", "#808040", "#808080", "#408080", "#c0c0c0", "#400040", "#ffffff",
];

/** "#rrggbb" の形に直す（直せなければ null）。 */
export function normalizeColor(text: string): string | null {
  const value = text.trim().replace(/^#?/, "#").toLowerCase();
  return /^#[0-9a-f]{6}$/.test(value) ? value : null;
}

/** 行の色を選ぶ（OK を押せば、最初の色のままでも塗る）。 */
export function ColorDialog(props: { title: string; initial: string; onDone: (color: string | null) => void }) {
  const [color, setColor] = useState(props.initial);
  const [text, setText] = useState(props.initial);
  const ok = useRef<HTMLButtonElement>(null);
  useEffect(() => ok.current?.focus(), []);
  const choose = (value: string) => {
    setColor(value);
    setText(value);
  };
  const accept = () => props.onDone(normalizeColor(text) ?? color);
  return (
    <Dialog title={props.title} onClose={() => props.onDone(null)}>
      <div className="dialog-label">基本の色</div>
      <div className="swatches">
        {BASIC_COLORS.map((value, i) => (
          <button
            key={i}
            type="button"
            className={value === color ? "swatch selected" : "swatch"}
            style={{ background: value }}
            title={value}
            onClick={() => choose(value)}
            onDoubleClick={() => props.onDone(value)}
          />
        ))}
      </div>
      <div className="color-row">
        <span className="swatch preview" style={{ background: normalizeColor(text) ?? color }} />
        <input
          className="edit color-text"
          value={text}
          maxLength={7}
          onChange={(event) => {
            setText(event.target.value);
            const value = normalizeColor(event.target.value);
            if (value) setColor(value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") accept();
          }}
        />
        <label className="button other-color">
          その他の色…
          <input type="color" value={color} onChange={(event) => choose(event.target.value.toLowerCase())} />
        </label>
      </div>
      <div className="buttons">
        <button ref={ok} type="button" className="button default" onClick={accept}>
          OK
        </button>
        <button type="button" className="button" onClick={() => props.onDone(null)}>
          キャンセル
        </button>
      </div>
    </Dialog>
  );
}
