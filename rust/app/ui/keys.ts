// キーボードのショートカット。Python 版と同じキーで、同じ働きのキーが複数あるものもここで受ける。

export type Action = "open" | "quit" | "zoomIn" | "zoomOut";

export interface KeyLike {
  key: string;
  code: string;
  ctrlKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  metaKey: boolean;
}

/** 押したキーの働き。ショートカットでなければ null。 */
export function actionOf(event: KeyLike): Action | null {
  if (!event.ctrlKey || event.altKey || event.metaKey) return null;
  const key = event.key.toLowerCase();
  // 日本語キーボードでは + が Shift+;、Shift+- が = になる。テンキーの +・- も使える。
  if (event.code === "Minus" || event.code === "NumpadSubtract" || key === "-") return "zoomOut";
  if (key === "+" || key === ";" || key === "=") return "zoomIn";
  if (event.shiftKey) return null;
  if (key === "o") return "open";
  if (key === "q") return "quit";
  return null;
}

/** メニューバーの頭文字（ファイル(F)・表示(V)）。 */
export const MENU_KEYS = "fv";

/** Alt＋頭文字ならその文字（メニューを開く）。そうでなければ null。 */
export function menuKeyOf(event: KeyLike): string | null {
  if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return null;
  const letter = event.code.startsWith("Key") ? event.code.slice(3).toLowerCase() : "";
  return letter.length === 1 && MENU_KEYS.includes(letter) ? letter : null;
}
