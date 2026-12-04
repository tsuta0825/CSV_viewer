// キーボードのショートカット。Python 版と同じキーで、同じ働きのキーが複数あるものもここで受ける。

export type Command =
  | "open"
  | "reload"
  | "quit"
  | "zoomIn"
  | "zoomOut"
  | "focusFilter"
  | "changeFilter"
  | "changeHighlight"
  | "aux"
  | "combined"
  | "focusJump"
  | "nextTab"
  | "prevTab"
  | "onlyPriority"
  | "setNone"
  | "shortcuts"
  | "settings"
  | "editColumns"
  | "manageSets"
  | "editExclude"
  | "colorRules"
  /** 列セット（0 始まり） */
  | `set:${number}`;

export interface KeyLike {
  key: string;
  code: string;
  ctrlKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  metaKey: boolean;
}

/** 押したキーの働き。ショートカットでなければ null。 */
export function commandOf(event: KeyLike): Command | null {
  if (event.altKey || event.metaKey) return null;
  if (!event.ctrlKey) {
    if (event.shiftKey) return null;
    if (event.key === "F5") return "reload";
    if (event.key === "F1") return "shortcuts";
    return null;
  }
  const key = event.key.toLowerCase();
  const code = event.code;
  if (code === "Tab") return event.shiftKey ? "prevTab" : "nextTab";
  if (!event.shiftKey && code === "PageDown") return "nextTab";
  if (!event.shiftKey && code === "PageUp") return "prevTab";
  // 日本語キーボードでは + が Shift+;、Shift+- が = になる。テンキーの +・- も使える。
  if (code === "Minus" || code === "NumpadSubtract" || key === "-") return "zoomOut";
  if (key === "+" || key === ";" || key === "=") return "zoomIn";
  if (event.shiftKey) {
    if (code === "KeyD") return "changeHighlight";
    if (code === "KeyA") return "combined";
    return null;
  }
  const digit = /^Digit(\d)$/.exec(code);
  if (digit) {
    const n = Number(digit[1]);
    return n === 0 ? "setNone" : `set:${n - 1}`;
  }
  const letters: Record<string, Command> = {
    KeyO: "open",
    KeyQ: "quit",
    KeyF: "focusFilter",
    KeyD: "changeFilter",
    KeyR: "aux",
    KeyG: "focusJump",
    KeyE: "onlyPriority",
    Comma: "settings",
  };
  return letters[code] ?? null;
}

/** メニューバーの頭文字（ファイル(F)・表示(V)・列(C)・行の色(R)・設定(S)・ヘルプ(H)）。 */
export const MENU_KEYS = "fvcrsh";

/** Alt＋頭文字ならその文字（メニューを開く）。そうでなければ null。 */
export function menuKeyOf(event: KeyLike): string | null {
  if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return null;
  const letter = event.code.startsWith("Key") ? event.code.slice(3).toLowerCase() : "";
  return letter.length === 1 && MENU_KEYS.includes(letter) ? letter : null;
}

/** メニューの項目の id から働きへ（画面で処理するもの）。 */
export function commandOfMenu(id: string): Command | null {
  const set = /^set_(\d+)$/.exec(id);
  if (set) return `set:${Number(set[1])}`;
  const table: Record<string, Command> = {
    open: "open",
    reload: "reload",
    quit: "quit",
    zoom_in: "zoomIn",
    zoom_out: "zoomOut",
    focus_filter: "focusFilter",
    change_filter: "changeFilter",
    change_highlight: "changeHighlight",
    aux: "aux",
    combined: "combined",
    focus_jump: "focusJump",
    next_tab: "nextTab",
    prev_tab: "prevTab",
    only_priority: "onlyPriority",
    set_none: "setNone",
    shortcuts: "shortcuts",
    settings: "settings",
    edit_columns: "editColumns",
    manage_sets: "manageSets",
    edit_exclude: "editExclude",
    color_rules: "colorRules",
  };
  return table[id] ?? null;
}
